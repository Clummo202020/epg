#!/usr/bin/env python3
"""
football_epg.py - XMLTV guide of football fixtures for IPTV event channels.

One file covers everything that used to be split across two scripts:
  * English clubs (top four tiers): every competition they play in
  * Non-English clubs: UEFA Champions League, Europa League and Conference League
  * Spanish clubs: La Liga (Real.Madrid.LaLiga, Barcelona.LaLiga ...)

Data comes from ESPN's public (unofficial, key-free) site API.

What this script does, and why (lessons from getting it working on MyTV Online
and PlaylistLabs):

  * FIXED CHANNEL IDS AND FILE NAME (default).  Channels are <club>.<competition>,
    e.g. Brentford.Prem, Arsenal.ChampsLge, and the output always overwrites
    OUTPUT_NAME below - the file name used on GitHub - so the raw link never
    changes.  PlaylistLabs re-reads that link and ADDS new programmes after the
    latest one it holds for each channel id; channels stay linked for good.
  * It never changes programmes it already holds, so when a kick-off time moves
    use --run-ids once: ids become <club>.<competition>Run<n> (Brentford.PremRun3),
    brand new to PlaylistLabs, so it takes the whole file; relink to those ids.
    The last run number is kept in football_epg_run.json next to this script.
    (--suffix N forces a run number.)  --unique gives a new file name each run.
  * FILLER PROGRAMMES.  Between now and each kick-off the channel shows
    "Brentford v Liverpool (Sat 17 Oct, 15:00)" with the match details,
    so the guide never says "No Information" before the match.  Filler is cut
    into blocks of at most 2 hours (on clock boundaries): PlaylistLabs skips
    programmes that run much longer than a normal 2-hour event.
    (--filler-hours changes the block length; 0 = one block per gap.)
  * STANDARD XMLTV HEADER (with the usual DOCTYPE line, as in the files that
    PlaylistLabs accepted with filler intact), UTF-8, every programme has a title,
    sub-title, description and categories. The file is re-read after writing to
    prove it parses.
  * All times are Europe/London (GMT/BST offsets written into each time).

Usage:
    python3 football_epg.py                 # next 10 days -> OUTPUT_NAME (fixed ids, overwrites)
    python3 football_epg.py --days 30       # next 30 days
    python3 football_epg.py --days 0        # rest of the season (to 30 June)
    python3 football_epg.py --run-ids       # fresh ids (Brentford.PremRun3) when kick-off times change
    python3 football_epg.py --suffix 12     # run ids with run 12 forced; later runs go on from it
    python3 football_epg.py --unique        # new file name each run: football_epg_<date-time>_<random>.xml
    python3 football_epg.py --english-only  # skip non-English clubs' UEFA channels
    python3 football_epg.py --channel-list channels.csv   # also write id,name list

Only the Python standard library is needed (the optional `certifi` package is
used for SSL certificates if installed). On Windows: pip install tzdata
"""

import argparse
import copy
import csv
import json
import os
import re
import ssl
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------
ESPN_BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer"
LONDON = ZoneInfo("Europe/London")
HEADERS = {"User-Agent": "Mozilla/5.0 (football_epg.py)"}

# display name -> (ESPN league slug, channel-id competition part)
COMPETITIONS = {
    "Premier League":         ("eng.1", "Prem"),
    "Championship":           ("eng.2", "Championship"),
    "League One":             ("eng.3", "League1"),
    "League Two":             ("eng.4", "League2"),
    "FA Cup":                 ("eng.fa", "FACup"),
    "Carabao Cup":            ("eng.league_cup", "Carabao"),
    "UEFA Champions League":  ("uefa.champions", "ChampsLge"),
    "UEFA Europa League":     ("uefa.europa", "Europa"),
    "UEFA Conference League": ("uefa.europa.conf", "ConfLeague"),
    # "La Liga" removed 18 Nov 2026 (user dropped La Liga from the playlists): its 20 club channels and fixtures are no longer built.
    #   To bring it back: "La Liga": ("esp.1", "LaLiga"), here and "La Liga" in OTHER_LEAGUES.
    "MLS":                    ("usa.1", "MLS"),                # MLS league matches (incl. the MLS Cup playoffs) only - no other competition
    "UEFA Nations League":    ("uefa.nations", "NationsLge"),   # used only by the Sky Sports+ streams channel
}

# 10 Nov 2026 (user: "just to spoil me", then "same token for the club in all competitions"): the 20 clubs below get a NEW id family
# token in EVERY competition id - Arsenal.Prem.9rtt, Arsenal.ChampsLge.9rtt, Arsenal.Carabao.9rtt ... - so PlaylistLabs loads their
# channels fresh (it keeps the first blocks it loads for an id). The list is FROZEN on purpose (promotion / relegation never changes an
# id). Token chosen once - NEVER change it (see the handover: new-id convention). A club promoted later has no token until added here.
PL_TOKEN = "9rtt"
PL_TOKEN_CLUBS = {
    "Arsenal", "Aston.Villa", "Bournemouth", "Brentford", "Brighton.Hove.Albion", "Chelsea", "Coventry.City", "Crystal.Palace",
    "Everton", "Fulham", "Hull.City", "Ipswich.Town", "Leeds.Utd", "Liverpool", "Manchester.City", "Manchester.Utd",
    "Newcastle.Utd", "Nottingham.Forest", "Sunderland", "Tottenham.Hotspur",
}


# 17 Nov 2026 (user: "new IDs please" - PlaylistLabs keeps the blocks it first loaded for an id, so Championship / League One / League Two /
# FA Cup / Carabao / Champions / Europa / Conference channels still showed the OLD wording and no 10-minute early LIVE): every club channel
# in those competitions that did not have a token yet gets a NEW id family token, one per family (the convention of 10 Nov). The list of tokens
# is FROZEN - NEVER change one. The 20 clubs in PL_TOKEN_CLUBS keep 9rtt in every competition. MLS, Nations League and La Liga ids are unchanged.
ID_TOKENS = {
    "Championship": "7kq2", "League1": "7kq2", "League2": "7kq2",        # English leagues
    "FACup": "x2cu", "Carabao": "4mwd",                                   # English cups (22 Nov 2026: FA Cup moved 4mwd -> x2cu, see club_id)
    "ChampsLge": "x8vn", "Europa": "x8vn", "ConfLeague": "x8vn",         # UEFA club competitions
}


def club_id(base, ext, suffix=""):
    """<Club>.<Competition>[.<token>][<run suffix>] - 9rtt for the clubs in PL_TOKEN_CLUBS, else the family token in ID_TOKENS (if any)."""
    tok = ID_TOKENS["FACup"] if ext == "FACup" else (PL_TOKEN if base in PL_TOKEN_CLUBS else ID_TOKENS.get(ext))   # 22 Nov 2026 (user): every FA Cup id (PL clubs too) gets the NEW token x2cu - PlaylistLabs lists none of the old FA Cup ids; nothing was linked to them
    return f"{base}.{ext}" + (f".{tok}" if tok else "") + suffix


# Leagues that define "English clubs".
ENGLISH_LEAGUES = ["Premier League", "Championship", "League One", "League Two"]

# Competitions in which non-English clubs also get channels.
UEFA_COMPETITIONS = ["UEFA Champions League", "UEFA Europa League", "UEFA Conference League"]

# Foreign leagues in which every club gets a channel (--english-only skips them).
# 8 Nov 2026 (user): "UEFA Nations League" joins the list - every national team gets a <Country>.NationsLge channel, like the
# clubs' Champions League channels, and (as with La Liga / MLS) it exists even when the team has no match in the window.
OTHER_LEAGUES = ["MLS", "UEFA Nations League"]       # "La Liga" removed 18 Nov 2026 (user)
NATIONS_COMP = "UEFA Nations League"
# 9 Nov 2026 (user): a Nations League match CONFIRMED on Prime Video (LiveOnSat lists "Prime Video UK PPV" for it - see
# add_prime_from_liveonsat) says so in its description; nothing is said for a match that is not confirmed.
NATIONS_NO_MATCH_DESC = ("{club} have no {comp} match listed in the next {days} days. This channel updates as soon as a "
                         "match is added.")

# Cup rounds / UEFA stages (ESPN doesn't say which round or matchday a match is in). Each entry is the
# first UK date of a round; a match gets the latest round that started on or before its
# date, so a postponed tie keeps its round until the next one starts. Dates are the
# confirmed 2026-27 round dates (EFL / The FA) - ADD NEXT SEASON'S IN SUMMER 2027; outside
# a table the secondary title is just the cup name (and the log says so).
CUP_ROUNDS = {
    "Carabao Cup": [                     # EFL: w/c dates, so start the Saturday before
        ("2026-07-25", "Preliminary Round"),
        ("2026-08-06", "1st Round"),
        ("2026-08-22", "2nd Round"),
        ("2026-09-05", "3rd Round"),
        ("2026-10-24", "4th Round"),
        ("2026-12-12", "Quarter-final"),
        ("2027-01-09", "Semi-final, 1st Leg"),
        ("2027-01-30", "Semi-final, 2nd Leg"),
        ("2027-03-20", "Final"),
        ("2027-03-28", None),            # season over
    ],
    "FA Cup": [                          # The FA: round Saturdays, start the Thursday before
        ("2026-10-15", "4th Qualifying Round"),
        ("2026-11-05", "1st Round"),
        ("2026-12-03", "2nd Round"),
        ("2027-01-07", "3rd Round"),
        ("2027-02-11", "4th Round"),
        ("2027-03-04", "5th Round"),
        ("2027-04-01", "Quarter-final"),
        ("2027-04-22", "Semi-final"),
        ("2027-05-20", "Final"),
        ("2027-05-29", None),            # season over
    ],
    "UEFA Champions League": [           # UEFA: start the Saturday before each matchday week
        # (MD7 date not published in my sources - any UCL match between MD6 and MD8 is MD7)
        ("2026-09-05", "Matchday 1"),
        ("2026-10-10", "Matchday 2"),
        ("2026-10-17", "Matchday 3"),
        ("2026-10-31", "Matchday 4"),
        ("2026-11-21", "Matchday 5"),
        ("2026-12-05", "Matchday 6"),
        ("2027-01-16", "Matchday 7"),
        ("2027-01-24", "Matchday 8"),
        ("2027-02-13", "Knockout Play-off, 1st Leg"),
        ("2027-02-20", "Knockout Play-off, 2nd Leg"),
        ("2027-03-06", "Round of 16, 1st Leg"),
        ("2027-03-13", "Round of 16, 2nd Leg"),
        ("2027-04-03", "Quarter-final, 1st Leg"),
        ("2027-04-10", "Quarter-final, 2nd Leg"),
        ("2027-04-24", "Semi-final, 1st Leg"),
        ("2027-05-01", "Semi-final, 2nd Leg"),
        ("2027-05-29", "Final"),
        ("2027-06-08", None),
    ],
    "UEFA Europa League": [
        ("2026-09-12", "Matchday 1"),
        ("2026-10-10", "Matchday 2"),
        ("2026-10-17", "Matchday 3"),
        ("2026-10-31", "Matchday 4"),
        ("2026-11-21", "Matchday 5"),
        ("2026-12-05", "Matchday 6"),
        ("2027-01-16", "Matchday 7"),
        ("2027-01-24", "Matchday 8"),
        ("2027-02-13", "Knockout Play-off, 1st Leg"),
        ("2027-02-20", "Knockout Play-off, 2nd Leg"),
        ("2027-03-06", "Round of 16, 1st Leg"),
        ("2027-03-13", "Round of 16, 2nd Leg"),
        ("2027-04-03", "Quarter-final, 1st Leg"),
        ("2027-04-10", "Quarter-final, 2nd Leg"),
        ("2027-04-24", "Semi-final, 1st Leg"),
        ("2027-05-01", "Semi-final, 2nd Leg"),
        ("2027-05-22", "Final"),
        ("2027-06-01", None),
    ],
    "UEFA Conference League": [
        # (semi-final dates assumed = Europa League's: 29 Apr / 6 May 2027)
        ("2026-10-10", "Matchday 1"),
        ("2026-10-17", "Matchday 2"),
        ("2026-10-31", "Matchday 3"),
        ("2026-11-21", "Matchday 4"),
        ("2026-12-05", "Matchday 5"),
        ("2026-12-12", "Matchday 6"),
        ("2027-02-13", "Knockout Play-off, 1st Leg"),
        ("2027-02-20", "Knockout Play-off, 2nd Leg"),
        ("2027-03-06", "Round of 16, 1st Leg"),
        ("2027-03-13", "Round of 16, 2nd Leg"),
        ("2027-04-03", "Quarter-final, 1st Leg"),
        ("2027-04-10", "Quarter-final, 2nd Leg"),
        ("2027-04-24", "Semi-final, 1st Leg"),
        ("2027-05-01", "Semi-final, 2nd Leg"),
        ("2027-05-29", "Final"),
        ("2027-06-08", None),
    ],
}


def cup_round(comp_name, day):
    """The round of a domestic cup match on this UK date, or None if not known."""
    table = CUP_ROUNDS.get(comp_name)
    if not table:
        return None
    found = None
    for start, name in table:
        if day >= date.fromisoformat(start):
            found = name
    if found is None:
        print(f"  WARNING: no {comp_name} round for {day} - update CUP_ROUNDS")
    return found


# League match weeks (ESPN doesn't say which match week a league match is in). 16 Nov 2026 (user): "Next Match: Championship (MW16)" - always in brackets - then the
# Premier League too ("Premier League (MW11)").
# Each entry is the first UK date of a round as listed in the 2026-27 fixture lists (Championship: vavel.com fixture list, which numbers the
# rounds; League One / League Two: the clubs' published fixture lists - both leagues play the same 46 round dates, and 21 Nov is MW16 in each;
# Premier League: the official fixture release of 19 June 2026 as listed on bryme.onrender.com, matching Hub Premier 1's "(MW11)" for 21 Nov).
# A match gets a match week only if it falls inside that round's window: a Saturday date = Fri to Mon, a Friday date = Fri to Mon, a Tuesday
# date = Tue to Thu, a Wednesday date = Tue to Thu, a Sunday date (last two Premier League rounds) = Fri to Mon, a Monday date = that Monday
# (windows never run into the next round). So a rearranged match played outside any round
# window gets no match week rather than a wrong one. Championship is entered to MW42 (10 Apr 2027) - ADD MW43-46 BY APRIL 2027; the Premier
# League is complete (MW38, 30 May 2027). NEXT SEASON'S ROUNDS IN SUMMER 2027; outside the table the secondary title is just the league name, as before.
LEAGUE_MATCHWEEKS = {
    "Championship": [
        ("2026-11-21", 16), ("2026-11-24", 17), ("2026-11-27", 18), ("2026-12-04", 19), ("2026-12-08", 20),
        ("2026-12-11", 21), ("2026-12-18", 22), ("2026-12-26", 23), ("2026-12-29", 24), ("2027-01-01", 25),
        ("2027-01-16", 26), ("2027-01-23", 27), ("2027-01-26", 28), ("2027-01-30", 29), ("2027-02-06", 30),
        ("2027-02-13", 31), ("2027-02-16", 32), ("2027-02-20", 33), ("2027-02-27", 34), ("2027-03-02", 35),
        ("2027-03-06", 36), ("2027-03-13", 37), ("2027-03-16", 38), ("2027-03-20", 39), ("2027-04-03", 40),
        ("2027-04-06", 41), ("2027-04-10", 42),
    ],
}
_EFL_LOWER_ROUNDS = [                    # League One and League Two share these round dates
    ("2026-11-14", 15), ("2026-11-21", 16), ("2026-11-28", 17), ("2026-12-01", 18), ("2026-12-12", 19),
    ("2026-12-19", 20), ("2026-12-26", 21), ("2026-12-29", 22), ("2027-01-01", 23), ("2027-01-09", 24),
    ("2027-01-16", 25), ("2027-01-19", 26), ("2027-01-23", 27), ("2027-01-30", 28), ("2027-02-06", 29),
    ("2027-02-09", 30), ("2027-02-13", 31), ("2027-02-20", 32), ("2027-02-27", 33), ("2027-03-06", 34),
    ("2027-03-13", 35), ("2027-03-20", 36), ("2027-03-26", 37), ("2027-03-29", 38), ("2027-04-03", 39),
    ("2027-04-10", 40), ("2027-04-13", 41), ("2027-04-17", 42), ("2027-04-24", 43), ("2027-04-27", 44),
    ("2027-05-01", 45), ("2027-05-08", 46),
]
LEAGUE_MATCHWEEKS["Premier League"] = [
    ("2026-11-07", 10), ("2026-11-21", 11), ("2026-11-28", 12), ("2026-12-02", 13), ("2026-12-05", 14), ("2026-12-12", 15),
    ("2026-12-19", 16), ("2026-12-26", 17), ("2026-12-30", 18), ("2027-01-02", 19), ("2027-01-06", 20), ("2027-01-16", 21),
    ("2027-01-23", 22), ("2027-01-30", 23), ("2027-02-06", 24), ("2027-02-10", 25), ("2027-02-20", 26), ("2027-02-27", 27),
    ("2027-03-03", 28), ("2027-03-13", 29), ("2027-03-20", 30), ("2027-04-10", 31), ("2027-04-17", 32), ("2027-04-24", 33),
    ("2027-05-01", 34), ("2027-05-08", 35), ("2027-05-15", 36), ("2027-05-23", 37), ("2027-05-30", 38),
]
LEAGUE_MATCHWEEKS["League One"] = _EFL_LOWER_ROUNDS
LEAGUE_MATCHWEEKS["League Two"] = _EFL_LOWER_ROUNDS


def _round_window(first, next_first):
    """(start, end) UK dates of a round from its listed first date (see LEAGUE_MATCHWEEKS), never running into the next round."""
    wd = first.weekday()                                  # Mon 0 ... Sun 6
    if wd == 5:                                           # Saturday: the Friday before to the Monday after
        start, end = first - timedelta(days=1), first + timedelta(days=2)
    elif wd == 4:                                         # Friday: Fri to Mon
        start, end = first, first + timedelta(days=3)
    elif wd == 1:                                         # Tuesday: Tue to Thu
        start, end = first, first + timedelta(days=2)
    elif wd == 0:                                         # Monday: that day only
        start, end = first, first
    elif wd == 2:                                         # Wednesday (Premier League midweek): Tue to Thu
        start, end = first - timedelta(days=1), first + timedelta(days=1)
    elif wd == 6:                                         # Sunday (Premier League last two rounds): Fri to Mon
        start, end = first - timedelta(days=2), first + timedelta(days=1)
    else:
        start, end = first, first + timedelta(days=2)
    if next_first is not None:
        end = min(end, next_first - timedelta(days=1))
    return start, end


def league_matchweek(comp_name, day):
    """The match week (a number) of a league match (Premier League or EFL) on this UK date, or None if not known."""
    table = LEAGUE_MATCHWEEKS.get(comp_name)
    if not table:
        return None
    firsts = [(date.fromisoformat(d), n) for d, n in table]
    for i, (first, n) in enumerate(firsts):
        start, end = _round_window(first, firsts[i + 1][0] if i + 1 < len(firsts) else None)
        if start <= day <= end:
            return n
    return None


def uefa_round_line(comp_name, rnd):
    """Short competition + round for a UEFA match description, e.g.
    "League Phase, MW5" or "Round of 16, 1st Leg".
    None for other competitions or when the round isn't known."""
    if comp_name not in UEFA_COMPETITIONS:
        return None
    # 19 Nov 2026 (user): "Europa League Match Day 5" is not wanted in the description - "League Phase" stays, and from the knockout
    # stages the round ("Knockout Play-off, 1st Leg", "Round of 16, 2nd Leg", "Final" ...) stays.
    if not rnd:
        return None
    mm = re.match(r"Matchday (\d+)$", rnd)
    if mm:                                   # league-phase matchdays: "League Phase, MW5" (19 Nov 2026, user)
        return f"League Phase, MW{mm.group(1)}"
    return rnd


# Fixtures with these statuses have no reliable kick-off and are skipped.
SKIP_STATUSES = {"STATUS_POSTPONED", "STATUS_CANCELED", "STATUS_CANCELLED",
                 "STATUS_ABANDONED", "STATUS_FORFEIT"}

# Club name tidy-ups, used in channel names, channel ids and match titles.
# Changing these changes channel ids, so leave them alone once mapped.
NAME_RULES = [
    (r"^AFC Bournemouth$", "Bournemouth"),
    (r"^Wolverhampton Wanderers$", "Wolves"),
    (r"^Milton Keynes Dons$", "MK Dons"),
    (r"^Feyenoord Rotterdam$", "Feyenoord"),
    (r"\bUnited\b", "Utd"),
]

RUN_STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "football_epg_run.json")


def load_last_run():
    try:
        with open(RUN_STATE_FILE, encoding="utf-8") as f:
            return int(json.load(f)["last_run"])
    except (OSError, ValueError, KeyError, TypeError):
        return 0


def save_last_run(n):
    try:
        with open(RUN_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump({"last_run": n}, f)
    except OSError as e:
        print(f"WARNING: could not save run number to {RUN_STATE_FILE}: {e}")
OUTPUT_NAME = "football_epg.xml"   # the file name on GitHub

# Club match blocks go LIVE this many minutes before kick-off (10 again from 17 Nov 2026, user; it was 0 = at kick-off 6-17 Nov, and 10 before 6 Nov).
# The 'Next Up' block is the last filler block and now ends at this early start; readers of the LIVE block start must add this back (event_epg.py FOOTBALL_LIVE_EARLY_MINUTES).
MATCH_EARLY_MINUTES = 10

# Premier League Goal Rush channel: one programme for every slot where at least
# GOAL_RUSH_MIN Premier League matches kick off at the same time (e.g. Sat 15:00).
GOAL_RUSH = True                   # False = leave the channel out
GOAL_RUSH_ID = "GoalRush3.id"      # 9 Nov 2026 (user): new id so PlaylistLabs loads fresh blocks (was GoalRush2.id)
GOAL_RUSH_COMP = "Premier League"
GOAL_RUSH_MIN = 2
GOAL_RUSH_EARLY_MINUTES = 10       # Goal Rush goes LIVE this many minutes before kick-off
# Channels to name at the end of each Goal Rush description, e.g.
# ["Hub Premier 1 (Singapore)", "Sky Sport 8 (New Zealand)"]; empty = none
GOAL_RUSH_ON = []

# The Goal Rush "main game" is whichever slot match these channels show live,
# read from the SPORT guide (the local file in the repo, else the GitHub copy).
GOAL_RUSH_MAIN_FROM = ["SG.HubPremier1", "NZ.SkySport8NZ", "HK.NowSportsPLTV"]   # first match wins (15 Nov 2026, user: Hub Premier 1, Sky Sport 8 NZ, Now Sports Premier League TV; was HK, SG, NZ)
GOAL_RUSH_GUIDE_FILE = "SPORT_epg.xml.gz"
GOAL_RUSH_GUIDE_URL = "https://raw.githubusercontent.com/Clummo202020/epg/main/SPORT_epg.xml.gz"
# PlaylistLabs never rewrites programmes it already holds, and broadcasters can
# change the main game late (25 Oct 2026: Liverpool v Brighton became Man Utd v
# Bournemouth the evening before). So the main game is only named from matchday:
#  - before matchday the channel runs "Coming up" blocks with a generic description
#    (no main game) up to GOAL_RUSH_REVEAL_HOUR on matchday, and nothing after that;
#  - the first run on matchday (04:41 UTC) adds the rest of that day's blocks and the
#    LIVE show with the main game, read from the SPORT guide at that moment.
# A slot whose main game still isn't listed on matchday keeps the generic description.
GOAL_RUSH_REVEAL_HOUR = 8          # UK time on matchday when the main-game blocks start

# One general channel for every UEFA match: a programme for each kick-off time,
# listing all the Champions / Europa / Conference League matches starting then.
UEFA_CHANNEL = True                # False = leave the channel out
UEFA_CHANNEL_ID = "UEFA.comps"
UEFA_CHANNEL_NAME = "UEFA Competitions"
UEFA_CHANNEL_TITLE = "Streams are live at match time only."
# With no UEFA kick-offs in range (between matchdays) the channel gets plain blocks this far
# ahead instead of nothing. Kept short: PlaylistLabs only adds after the last programme it
# holds, so the next matchday's live blocks must be able to follow on a later run.
UEFA_IDLE_HOURS = 72        # 10 Nov 2026: 3 days (was 240/10 days, then 24h before that - see DUMMY_DAYS)t refresh)
# Generic (all-sport) streaming services: plain 2-hour blocks with the same
# title and description, not tied to any fixtures. (id, name, title, description)
DUMMY_CHANNELS = [
    ("peacock.liveUSA", "Peacock", "Stream is live at event time only.",
     "Peacock, live sports streaming."),
    ("stan.au", "Stan Sport", "Stream is live at event time only.",
     "Stan Sport, live sports streaming."),
    ("paramountplus.us", "Paramount+", "Stream is live at event time only.",
     "Paramount+, live sports streaming."),
    ("hbomax.uk", "HBO Max", "Stream is live at event time only.",
     "HBO Max, live sports streaming."),
    ("sportsnetplus.ca", "Sportsnet+", "Stream is live at event time only.",
     "Sportsnet+, live sports streaming."),
    ("tsnplus.ca", "TSN+", "Stream is live at event time only.",
     "TSN+, live sports streaming."),
    ("tod.qa", "TOD", "Stream is live at event time only.",
     "TOD, live sports streaming."),
    ("skysports+.uk", "Sky Sports+", "Live at event time only.",
     "Skysports+ is a streaming service. No programme guide is available. "
     "You will need to scroll through the channels to see what's on where."),
    ("aussie.rules", "Aussie Rules", "Stream is live at event time only",
     "Aussie Rules footy from the Australian Football League (AFL)."),
    ("darts.uk", "Darts", "Stream is live at event time only.",
     "Live darts events from around the world."),
    ("espn+.us", "ESPN+", "Stream is live at event time only.",
     "Live sports from ESPN+ in the USA"),
    ("gaelic.sports", "Gaelic Sports", "Stream is live at event time only.",
     "Gaelic Football, Hurling and Camogie. Live from Ireland."),
    ("replay.uk", "Game Replays", "Replays",
     "See INFO channel for schedules."),
    # 22 Nov 2026 (user): NFL / NBA / NHL replay channels. The "<league> REPLAY 1..n" rows all shared one generic id and the INFO / HIGHLIGHTS rows used
    # dummy ids, so each league now has three ids of its own (new family token r6hv): ...Replay (the numbered full-game replay streams, one id for
    # every number), ...ReplayHighlights and ...ReplayInfo. Link each row to its id.
    ("NFLReplay.r6hv", "NFL Replays", "NFL Full Game Replay",
     "NFL full game replay. To find which game is on which channel, check the NFL REPLAY INFO channel."),
    ("NFLReplayHighlights.r6hv", "NFL Replay Highlights", "NFL Replay Highlights",
     "Highlights of all NFL games played this week."),
    ("NFLReplayInfo.r6hv", "NFL Replay Info", "NFL Replay Info",
     "NFL REPLAY INFO. To find out which game replay is on which channel, check here."),
    ("NBAReplay.r6hv", "NBA Replays", "NBA Full Game Replay",
     "NBA full game replay. To find which game is on which channel, check the NBA REPLAY INFO channel."),
    ("NBAReplayHighlights.r6hv", "NBA Replay Highlights", "NBA Replay Highlights",
     "Highlights of all NBA games played this week."),
    ("NBAReplayInfo.r6hv", "NBA Replay Info", "NBA Replay Info",
     "NBA REPLAY INFO. To find out which game replay is on which channel, check here."),
    ("NHLReplay.r6hv", "NHL Replays", "NHL Full Game Replay",
     "NHL full game replay. To find which game is on which channel, check the NHL REPLAY INFO channel."),
    ("NHLReplayHighlights.r6hv", "NHL Replay Highlights", "NHL Replay Highlights",
     "Highlights of all NHL games played this week."),
    ("NHLReplayInfo.r6hv", "NHL Replay Info", "NHL Replay Info",
     "NHL REPLAY INFO. To find out which game replay is on which channel, check here."),
    ("mls.na", "MLS", "Stream is live at match time only.",
     "Major League Soccer from North America."),
    ("nrl.aus", "NRL", "Stream is live at event time only.",
     "Rugby League action from Australia"),
    ("ppv.events", "PPV Events", "Stream is live at event time only.",
     "Live Pay Per View events from around the world."),
    ("rugby.union", "Rugby Union", "Stream is live at event time only.",
     "Live Rugby from around the world."),
    ("rugby.league", "Super League Rugby", "Stream is live at event time only.",
     "Action from the Bet Fred Super League."),
    ("usaevents.us", "USA Events", "Stream is live at event time only.",
     "Various live events streamed for American TV."),
    ("canadalive.ca", "Canada Events", "Stream is live at event time only.",
     "Various live events streamed for Canadian TV."),
    ("dazn.live", "DAZN", "Stream is live at event time only.",
     "DAZN, live sports streaming."),
    ("nfl.usa", "NFL", "Stream is live at event time only.",
     "Live American football from the NFL."),
    ("mlb.usa", "MLB", "Stream is live at event time only.",
     "Live baseball from the MLB."),
    ("nba.usa", "NBA", "Stream is live at event time only.",
     "Live basketball from the NBA."),
    ("nhl.usa", "NHL", "Stream is live at event time only.",
     "Live ice hockey from the NHL."),
    ("boxing.live", "Boxing", "Stream is live at event time only.",
     "Live boxing from around the world."),
    # Azam Sports 1-4 (Tanzania, 29 Oct 2026): no programme guide anywhere, so plain blocks with a description
    *[(f"azamsports{n}.tz", f"Azam Sports {n}", "Stream is live at event time only.",
       f"Azam Sports {n} from Azam TV, Tanzania. Tanzanian and East African football, "
       f"other local sport and, at times, live English football. No programme guide is available.")
      for n in range(1, 5)],
    # Hub Premier 7-11 (StarHub, Singapore, 31 Oct 2026): not in StarHub's guide or epgshare (only Hub Premier 1-6
    # are), so plain blocks with a description. 8 = data channel, 7 and 9-11 = overflow channels.
    ("hubpremier8.sg", "Hub Premier 8", "Stream is live at event time only.",
     "Hub Premier 8 (StarHub, Singapore): Premier League data channel - live scores, stats and match data "
     "during Premier League games. No programme guide is available."),
    *[(f"hubpremier{n}.sg", f"Hub Premier {n}", "Stream is live at event time only.",
       f"Hub Premier {n} (StarHub, Singapore): overflow channel for Premier League matches that don't fit on "
       f"Hub Premier 1-6, used when several games kick off at the same time. No programme guide is available.")
      for n in (7, 9, 10, 11)],
    # Sportsnet World Extra 1-4 (Canada, 30 Oct 2026): overflow channels with no guide anywhere
    *[(f"sportsnetworldextra{n}.ca", f"Sportsnet World Extra {n}", "Stream is live at event time only.",
       f"Sportsnet World Extra {n} (Canada): extra Sportsnet World channel for international football and "
       f"rugby matches that don't fit on the main channel. No programme guide is available.")
      for n in range(1, 5)],
    # Cricbuzz / STARZPLAY Cricbuzz (30 Oct 2026): streaming-only cricket channels, no guide anywhere
    ("cricbuzz.live", "Cricbuzz", "Stream is live at event time only.",
     "Cricbuzz: live international and franchise cricket when a match is on. No programme guide is available."),
    *[(f"starzplaycricbuzz{n}.live", f"STARZPLAY Cricbuzz {n}", "Stream is live at event time only.",
       f"STARZPLAY Cricbuzz {n}: live cricket (internationals, PSL, ILT20 and more) when a match is on. "
       f"No programme guide is available.") for n in (1, 2)],
    # STARZPLAY Sports 1 and 3 (MENA, 30 Oct 2026; the provider labels them AD Sports Premium): no guide anywhere -
    # STARZPLAY Sports 2 has a listing in the SPORT guide as AE.ADSportsPremium
    *[(f"starzplaysports{n}.ae", f"STARZPLAY Sports {n}", "Stream is live at event time only.",
       f"STARZPLAY Sports {n} (Middle East): Serie A, UFC, cricket and more, live and replays. "
       f"No programme guide is available.") for n in (1, 3)],
]
DUMMY_HOURS = 2          # block length

# Clubs with no match in their own league during the window (3 Nov 2026): English clubs (top four tiers) and La Liga clubs
# always get a channel for their own league. With no match listed it shows these blocks, so the row never reads
# "No information" (for example League One / Two clubs on an FA Cup weekend). Everything is stated plainly - no "Next
# Match" when there is none.
NO_MATCH_CHANNELS = True
NO_MATCH_HOURS = 6        # block length
NO_MATCH_TITLE = "No {comp} match listed in the next {days} days"
NO_MATCH_SUB = "No match scheduled"
NO_MATCH_DESC = ("{club} have no {comp} match listed in the next {days} days. This could be a cup weekend, an "
                 "international break or a fixture that has not been announced yet. This channel updates as soon as "
                 "a match is added.")
CLUB_LEAGUE = {}          # {team_id: competition name}, filled by fetch_english_clubs / fetch_other_league_clubs
OTHER_CLUBS = {}          # {team_id: name} for the clubs of OTHER_LEAGUES
MLS_SUFFIX = re.compile(r"\s+(?:FC|SC|CF)$")     # MLS club names: drop the trailing FC / SC / CF
FIXTURE_WINDOW_DAYS = 10 # 10 Nov 2026: the number SHOWN in "no match listed in the next N days" text = the real fixture look-ahead (10).
                         # The 3-day placeholder-reach change had accidentally turned the on-screen wording into "next 3 days".
F1_LOOKAHEAD_DAYS = 10   # 10 Nov 2026: how far ahead REAL F1 sessions are listed - kept at 10 (f1_channels used to take DUMMY_DAYS, so cutting
                         # the placeholder reach to 3 days also cut the F1 session look-ahead to 3 days by mistake)
DUMMY_DAYS = 3           # 10 Nov 2026: cut from 10 - PlaylistLabs keeps the first blocks it loads for an id (the "also live on
                         # Amazon Prime Video" line never reached the Nations League channels it had already loaded), so a 10-day
                         # placeholder reach could sit in front of a real fixture for days once that fixture enters the window.
                         # Real match blocks (fetched fixtures) are NOT limited by this - only "no match" / idle filler.

UEFA_CHANNEL_DESC = ("Matches that fall under the UEFA umbrella.\n\n"
                     "Club competitions: Champions League, Europa League, "
                     "Conference League, and Super Cup.")
FILLER_HOURS = 2          # longest filler block in hours (0 = one block per gap)
DOCTYPE = True            # write the standard XMLTV DOCTYPE line
COUNTDOWN = False         # add "- kick-off in 2d 23h" to each filler block
# "This match has now ended" (3 Nov 2026): a club channel whose LAST listed match finishes soon (or already has) gets
# these blocks after the final whistle, so a match id such as Manchester.Utd.ChampsLge doesn't go blank ("outdated" in
# PlaylistLabs) the moment the match ends. The next run drops the finished match, so this only has to last until then.
ENDED_FILLER = True
ENDED_TEXT = "This match has now ended"
ENDED_HOURS = 12                  # how long the blocks run after the final whistle
ENDED_LOOKAHEAD_HOURS = 36        # only for a last match that ends within this many hours from now (or already has)
# Idle tail (8 Nov 2026, user: F1, Setanta, Goal Rush, Scottish clubs "missing" = "No information available"): a channel
# used to END at its last listed match / session, and PlaylistLabs keeps the file it fetched until the next refresh, so
# every channel whose last block had finished went blank for hours. Now every such channel runs on to the end of the
# window (TAIL_DAYS) in TAIL_HOURS blocks with plain wording (a club: "No further ... match listed"; a stream channel:
# its own idle text). A show dict can carry "tail": (title, sub, desc, comp); club channels get one automatically.
TAIL_DAYS = DUMMY_DAYS
TAIL_HOURS = 6      # 22 Nov 2026: was 24 - every channel PlaylistLabs does NOT list (Carabao / FA Cup, no match in the window) is made only of 24-hour blocks; all others use 2-6 hour blocks
CUP_IDLE_DAYS = 7       # 22 Nov 2026: cup / UEFA channels with no match in the window now carry 14 days of daily blocks (was TAIL_DAYS = 3); PlaylistLabs' picker
                        # lists no Carabao / FA Cup channel - every one has only 3 programmes (League / Europa channels have 48+) - so give them a normal span
TAIL_TITLE = "No further {comp} match listed in the next {days} days"
TAIL_SUB = "No match scheduled"
TAIL_DESC = ("{club}: no further {comp} match is listed in the next {days} days. This channel updates as soon as a "
             "match is added.")
# 8 Nov 2026 (user): F1 with nothing on uses the same generic listing as the events guide's empty slots.
# (9 Nov, user: Setanta Sports / Sky Sports+ / Premier League+ keep their own "Live at event time only." + description.)
# Cup / European club channels (8 Nov 2026, user: Carabao Cup, UEFA competitions "missing"): a club's FA Cup / Carabao Cup /
# Champions / Europa / Conference League channel only exists while it has a match in the window, so between rounds the id
# vanished and every row linked to it read "No information available". football_cup_channels.json lists every such id the
# guide has held; one with no match now gets plain "no match listed" blocks (cup_idle_channels).
CUP_CHANNELS_FILE = "football_cup_channels.json"
CUP_IDLE_DESC = ("{club}: no {comp} match is listed in the next {days} days. This channel updates as soon as a match is "
                 "added.")
GENERIC_TITLE = "No streams available at this time"
GENERIC_DESC = "The next race schedule will be available nearer the time."   # 11 Nov 2026 (user): F1 idle description (GENERIC_DESC is used ONLY by the F1 channels); was "No streams available at this time. Check back later."
# 9 Nov 2026 (user: "Goal Rush says no streams available - can we add a generic filler when it isn't a Premier League matchday?")
GOAL_RUSH_IDLE_TITLE = "Goal Rush"
GOAL_RUSH_IDLE_DESC = ("Goal Rush. Live action from every Premier League matchday, when two or more matches kick off at the "
                       "same time. No Premier League matchday is listed at the moment - this channel updates as soon as "
                       "one is added.")
FILLER_STYLE = "plain"    # "plain": "Brentford v Liverpool (Sat 17 Oct, 15:00)"
                          # "next":  "Next: Brentford v Liverpool - Sat 17 Oct, 15:00"


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
def _ssl_context():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


CTX = _ssl_context()


class NoData(Exception):
    """ESPN answered 400/404 (bad slug or no data for that request)."""
    def __init__(self, code):
        super().__init__(f"HTTP {code}")
        self.code = code


def get_json(url, params=None, retries=3):
    """Parsed JSON, or None (with a warning) if ESPN can't be reached after a few tries,
    so one failed request leaves a gap instead of stopping the whole run."""
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    last_err = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=60, context=CTX) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as e:
            if e.code in (400, 404):
                raise NoData(e.code)
            last_err = f"HTTP {e.code}"
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            last_err = str(getattr(e, "reason", e))
        time.sleep(1.5 * (attempt + 1))
    print(f"  WARNING: could not fetch {url}: {last_err} - skipped", file=sys.stderr)
    return None


# --------------------------------------------------------------------------
# ESPN data
# --------------------------------------------------------------------------
def fetch_english_clubs():
    """{team_id: name} for every club in the top four English tiers."""
    clubs = {}
    for comp in ENGLISH_LEAGUES:
        slug = COMPETITIONS[comp][0]
        print(f"Fetching clubs: {comp} ...")
        try:
            data = get_json(f"{ESPN_BASE}/{slug}/teams", {"limit": 100})
            teams = data["sports"][0]["leagues"][0]["teams"] if data else []
        except NoData:
            print(f"  WARNING: no team list for {slug}")
            continue
        except (KeyError, IndexError, TypeError):
            teams = []
        for t in teams:
            team = t.get("team") or {}
            if team.get("id"):
                clubs[str(team["id"])] = short_name(team.get("displayName") or team.get("name"))
                CLUB_LEAGUE.setdefault(str(team["id"]), comp)
        print(f"  {len(teams)} clubs")
    return clubs


def fetch_other_league_clubs():
    """{team_id: name} for the clubs of OTHER_LEAGUES (La Liga, MLS, the Nations League's national teams): their own channel exists even without a match."""
    clubs = {}
    for comp in OTHER_LEAGUES:
        slug = COMPETITIONS[comp][0]
        print(f"Fetching clubs: {comp} ...")
        try:
            data = get_json(f"{ESPN_BASE}/{slug}/teams", {"limit": 100})
            teams = data["sports"][0]["leagues"][0]["teams"] if data else []
        except NoData:
            print(f"  WARNING: no team list for {slug}")
            continue
        except (KeyError, IndexError, TypeError):
            teams = []
        for t in teams:
            team = t.get("team") or {}
            if team.get("id"):
                nm = short_name(team.get("displayName") or team.get("name"))
                if comp == "MLS" and nm:                  # "Atlanta Utd FC" -> "Atlanta Utd", "Inter Miami CF" -> "Inter Miami"
                    nm = MLS_SUFFIX.sub("", nm)
                clubs[str(team["id"])] = nm
                CLUB_LEAGUE.setdefault(str(team["id"]), comp)
        print(f"  {len(teams)} clubs")
    return clubs


def fetch_events(start, end):
    """{competition: [event, ...]}. ESPN wants one request per day."""
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    out = {}
    for comp, (slug, _) in COMPETITIONS.items():
        print(f"Fetching fixtures: {comp} ...")
        try:
            get_json(f"{ESPN_BASE}/{slug}/scoreboard", {"dates": f"{start:%Y%m%d}"})
        except NoData as e:
            print(f"  WARNING: ESPN rejected '{slug}' (HTTP {e.code}) - skipping")
            out[comp] = []
            continue

        def grab(day):
            try:
                data = get_json(f"{ESPN_BASE}/{slug}/scoreboard", {"dates": f"{day:%Y%m%d}"})
            except NoData:
                return []
            return (data or {}).get("events") or []

        events, seen = [], set()
        with ThreadPoolExecutor(max_workers=8) as pool:
            for day_events in pool.map(grab, days):
                for ev in day_events:
                    if ev.get("id") not in seen:
                        seen.add(ev.get("id"))
                        events.append(ev)
        print(f"  {len(events)} fixtures")
        out[comp] = events
    return out


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def utd(text):
    """'United' -> 'Utd' anywhere in free text (venues, round notes ...)."""
    return re.sub(r"\bUnited\b", "Utd", text, flags=re.I) if text else text


def short_name(name):
    if not name:
        return name
    for pattern, repl in NAME_RULES:
        name = re.sub(pattern, repl, name, flags=re.I)
    return name


def slugify(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-zA-Z0-9]+", ".", text).strip(".")


def parse_espn_time(s):
    """ESPN dates look like '2026-10-17T14:00Z' (UTC)."""
    s = s.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(s).astimezone(timezone.utc)
    except ValueError:
        return datetime.strptime(s[:16], "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)


def xmltv_time(dt):
    return dt.astimezone(LONDON).strftime("%Y%m%d%H%M%S %z")


# --------------------------------------------------------------------------
# Matches and channels
# --------------------------------------------------------------------------
def collect_matches(events_by_comp, match_minutes):
    matches, seen = [], set()
    for comp_name, events in events_by_comp.items():
        for ev in events:
            comp = (ev.get("competitions") or [{}])[0]
            status = ((ev.get("status") or {}).get("type") or {}).get("name", "")
            if status in SKIP_STATUSES or not ev.get("date") or ev.get("id") in seen:
                continue
            sides = {c.get("homeAway"): c for c in comp.get("competitors", [])}
            if "home" not in sides or "away" not in sides:
                continue
            seen.add(ev.get("id"))
            h, a = sides["home"].get("team") or {}, sides["away"].get("team") or {}
            title = f"{short_name(h.get('displayName'))} v {short_name(a.get('displayName'))}"
            start = parse_espn_time(ev["date"])
            ko = start.astimezone(LONDON)

            notes = [n.get("headline") for n in comp.get("notes", []) if n.get("headline")]
            rnd = cup_round(comp_name, ko.date())       # e.g. "Carabao Cup 4th Round"
            mw = league_matchweek(comp_name, ko.date())     # EFL leagues only, e.g. 16 -> "Championship MW16"
            if comp_name in UEFA_COMPETITIONS:
                sub = comp_name                      # 19 Nov 2026 (user): no "Matchday 5" / round in the secondary title - it is in the description
            elif rnd:
                sub = f"{comp_name} {rnd}"
            else:
                # 20 Nov 2026 (user): "Premier League (Matchweek 11)" / "Championship (Matchweek 16)" - the league name stays (the group isn't always
                # visible) and the match week is spelled out; the club channels only carry their own league
                sub = utd((f"{comp_name} (Matchweek {mw})" if mw else comp_name) + (f" - {notes[0]}" if notes else ""))

            tbc = comp.get("timeValid") is False             # ESPN's time is only a placeholder
            desc = []               # the teams are in the title and the competition in the secondary title (17 Nov, user: not repeated here)
            uline = uefa_round_line(comp_name, rnd)      # UEFA only: "League Phase." / "Round of 16, 1st Leg." (19 Nov 2026, user: no "Europa League Match Day 5")
            if uline:
                desc.append(f"{uline}.")
            venue = comp.get("venue") or {}
            venue_txt = ""
            if venue.get("fullName"):
                venue_txt = venue["fullName"]              # 17 Nov (user): the stadium only, no city / town
                desc.append(f"{venue_txt}.")
            desc.append("Kick-off time to be confirmed." if tbc else f"Kick-off: {ko:%H:%M}.")

            matches.append({
                "comp": comp_name, "title": title, "sub": sub, "desc": utd(" ".join(desc)), "_core": utd(" ".join(desc)),
                "venue": utd(venue_txt), "uline": f"{uline}." if uline else "",
                "start": start, "stop": start + timedelta(minutes=match_minutes),
                "when": f"{ko:%a %d %b}, {'TBC' if tbc else f'{ko:%H:%M}'}",
                "teams": [h, a], "tbc": tbc,
            })
    return matches


_SPORT_GUIDE = []                    # parsed SPORT guide, read once per run ([root] or [None])


def _sport_guide_root():
    """The SPORT guide (local copy in the repo, else GitHub) as an XML root, or None."""
    import gzip
    if _SPORT_GUIDE:
        return _SPORT_GUIDE[0]
    root = None
    local = os.path.join(os.path.dirname(os.path.abspath(__file__)), GOAL_RUSH_GUIDE_FILE)
    try:
        if os.path.exists(local):
            with open(local, "rb") as f:
                raw = f.read()
        else:
            req = urllib.request.Request(GOAL_RUSH_GUIDE_URL, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=60, context=CTX) as resp:
                raw = resp.read()
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        root = ET.fromstring(raw)
    except Exception as e:          # no guide = no main game / no filtering, never a failed run
        print(f"  WARNING: could not read the SPORT guide ({e})")
    _SPORT_GUIDE.append(root)
    return root


def load_guide_listings(channel_ids):
    """[(channel, start, stop, text)] for these channels in the SPORT guide, in the order given."""
    root = _sport_guide_root()
    if root is None:
        return []
    order = {c: i for i, c in enumerate(channel_ids)}
    out = []
    for p in root.iter("programme"):
        if p.get("channel") not in order:
            continue
        try:
            start = datetime.strptime(p.get("start"), "%Y%m%d%H%M%S %z")
            stop = datetime.strptime(p.get("stop"), "%Y%m%d%H%M%S %z")
        except (TypeError, ValueError):
            continue
        text = " ".join((e.text or "") for e in p if e.tag in ("title", "sub-title", "desc"))
        out.append((p.get("channel"), start, stop, text))
    out.sort(key=lambda r: order[r[0]])           # channel priority order
    return out


def load_main_game_listings():
    """[(start, stop, text)] for the GOAL_RUSH_MAIN_FROM channels in the SPORT guide."""
    return [(a, b, t) for _, a, b, t in load_guide_listings(GOAL_RUSH_MAIN_FROM)]


TEAM_ALIASES = {
    "manchester utd": ["man utd", "man united", "manchester united"],
    "manchester city": ["man city"],
    "republic of ireland": ["ireland"], "ireland": ["republic of ireland"],
    "czechia": ["czech republic"], "czech republic": ["czechia"],
    "turkiye": ["turkey"], "turkey": ["turkiye"],
    "bosnia herzegovina": ["bosnia & herzegovina", "bosnia"],
    "paris saint germain": ["psg", "paris sg"],
    "psg": ["paris saint germain", "paris saint-germain"],
    "inter": ["inter milan", "internazionale"],
    "inter milan": ["inter", "internazionale"],
    "internazionale": ["inter", "inter milan"],
    "bayern munich": ["bayern", "fc bayern munchen", "bayern munchen"],
    "bayern munchen": ["bayern munich", "bayern"],
    "atletico madrid": ["atletico", "atl madrid"],
    "bodo/glimt": ["bodo glimt"], "bodo glimt": ["bodo/glimt"],
    "sporting cp": ["sporting lisbon", "sporting"],
    "sporting lisbon": ["sporting cp"],
    "psv eindhoven": ["psv"], "psv": ["psv eindhoven"],
    "rc lens": ["lens"], "lens": ["rc lens"],
    "vfb stuttgart": ["stuttgart"], "stuttgart": ["vfb stuttgart"],
    "roma": ["as roma"], "as roma": ["roma"],
    "fenerbahce": ["fenerbahce"],
    "tottenham hotspur": ["spurs", "tottenham"],
    "wolves": ["wolverhampton"],
    "nottingham forest": ["nott'm forest", "notts forest", "forest"],
    "brighton & hove albion": ["brighton"],
    "crystal palace": ["palace"],
    "aston villa": ["villa"],
    "west ham utd": ["west ham"],
    "newcastle utd": ["newcastle"],
    "leeds utd": ["leeds"],
    "sheffield utd": ["sheffield united", "sheff utd"],
    "sheffield wednesday": ["sheff wed", "sheffield wed"],
    "west bromwich albion": ["west brom"],
    "queens park rangers": ["qpr"],
    "milton keynes dons": ["mk dons"],
}
AMBIGUOUS_FIRST_WORDS = {"manchester", "west", "sheffield", "nottingham", "aston", "crystal",
                         "queens", "afc", "fc", "real", "athletic", "bristol"}


_NORM_LETTERS = str.maketrans({"ø": "o", "Ø": "O", "æ": "ae", "Æ": "AE", "ß": "ss", "đ": "d", "Đ": "D", "ł": "l", "Ł": "L",
                               "ı": "i", "œ": "oe", "Œ": "OE"})      # letters NFKD does not turn into ASCII (Bodø, Fenerbahçe ok)


def _norm(text):
    text = unicodedata.normalize("NFKD", (text or "").translate(_NORM_LETTERS)).encode("ascii", "ignore").decode().lower()
    return " " + re.sub(r"[^a-z0-9'&]+", " ", text.replace(" and ", " & ")) + " "


def _aliases(name):
    n = _norm(name).strip()
    names = {n, n.replace(" utd", " united"), n.replace("&", "and")}
    names.update(TEAM_ALIASES.get(n, []))
    first = n.split()[0] if n else ""
    if first and first not in AMBIGUOUS_FIRST_WORDS and len(first) > 3:
        names.add(first)
    return [_norm(a) for a in names if a]


# --------------------------------------------------------------------------
# UK broadcasters from live-footballontv.com (9 Nov 2026, user): "Some Champions League matches are on Prime Video (and HBO
# Max)". The site lists, per competition, every match with its UK broadcasters (TNT Sports N, Amazon Prime Video, HBO Max,
# or TBC). A match found there (same London date and kick-off time, both teams) gets "Live on TNT Sports 2 and HBO Max." added to
# its description. Matches not found, "TBC" and a failed download add nothing. Add a competition = one line in TV_PAGES.
# --------------------------------------------------------------------------
TV_LISTINGS = True                  # False = leave the broadcaster lines out
TV_PAGES = {
    "UEFA Champions League": "https://www.live-footballontv.com/live-champions-league-football-on-tv.html",
}
TV_NOTE = "This match is also live on {chs}."
TV_ONLY = ["Amazon Prime Video"]    # only these broadcasters are mentioned (user, 9 Nov: nothing for TNT Sports / HBO Max); None = all
# 17 Nov 2026 (user): "Amazon Prime Video" is named ONLY when the match is included with a Prime membership (the Champions League Tuesday game);
# no "(included with Prime)" label any more. Anything on Prime that costs extra (pay-per-view: the Nations League, Bundesliga, Ligue 1 ...) is NOT
# listed at all - PRIME_COMPS below is the Champions League only.
TV_RENAME = {}
TV_TIME_TOLERANCE_MIN = 20


def fetch_text(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=60, context=CTX) as resp:
        return resp.read().decode("utf-8", "replace")


def parse_tv_page(html_text):
    """[{start (London datetime), home, away, channels [str]}] from a live-footballontv.com competition page."""
    import html as _html
    out, day = [], None
    for m in re.finditer(r'<div class="fixture-date">(.*?)</div>|<div class="fixture">(.*?)</div></div></div>',
                         html_text, re.S):
        if m.group(1) is not None:
            d = re.search(r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+)\s+(\d{4})", _html.unescape(m.group(1)))
            day = None
            if d:
                try:
                    day = datetime.strptime(f"{d.group(1)} {d.group(2)} {d.group(3)}", "%d %B %Y").date()
                except ValueError:
                    day = None
            continue
        if day is None:
            continue
        f = m.group(2)
        tm = re.search(r'class="fixture__time">\s*(\d{1,2}):(\d{2})', f)
        tt = re.search(r'class="fixture__teams">(.*?)</div>', f, re.S)
        if not tm or not tt:
            continue
        teams = re.split(r"\s+v\s+", _html.unescape(re.sub(r"<[^>]+>", "", tt.group(1))).strip(), maxsplit=1)
        if len(teams) != 2:
            continue
        chs = []
        for c in re.findall(r'<span class="channel-pill"[^>]*>(.*?)</span>', f, re.S):
            c = _html.unescape(re.sub(r"<[^>]+>", "", c)).strip()
            c = re.sub(r"\s*\bTBC\b$", "", c).strip()          # "TNT Sports TBC" -> "TNT Sports"; "TBC" -> nothing
            if c and c not in chs:
                chs.append(c)
        start = datetime(day.year, day.month, day.day, int(tm.group(1)), int(tm.group(2)), tzinfo=LONDON)
        out.append({"start": start, "home": teams[0].strip(), "away": teams[1].strip(), "channels": chs})
    return out


def _same_team(espn_name, site_name):
    a = set(_aliases(short_name(espn_name)))
    b = set(_aliases(site_name)) | set(_aliases(short_name(site_name)))     # 13 Nov 2026: the site writes "AFC Bournemouth", our short name is "Bournemouth"
    return bool(a & b)


def tv_find(m, listings):
    """The parsed listing for match m (same kick-off time, both teams), or None."""
    if len(m.get("teams") or []) != 2:
        return None
    h, a = (t.get("displayName") for t in m["teams"])
    for L in listings:
        if abs((L["start"] - m["start"]).total_seconds()) > TV_TIME_TOLERANCE_MIN * 60:
            continue
        if _same_team(h, L["home"]) and _same_team(a, L["away"]):
            return L
    return None


def tv_note_for(m, listings):
    """The 'Live on ...' sentence for match m from the parsed listings, or '' (not listed, or broadcaster still TBC)."""
    L = tv_find(m, listings)
    if not L or not L["channels"]:
        return ""
    chs = [TV_RENAME.get(c, c) for c in L["channels"] if TV_ONLY is None or c in TV_ONLY]
    if not chs:
        return ""
    names = chs[0] if len(chs) == 1 else ", ".join(chs[:-1]) + " and " + chs[-1]
    return TV_NOTE.format(chs=names)


def add_tv_listings(matches, pages=None, fetch=None):
    """Append the broadcaster sentence to the description of every match found on the TV pages. Never raises."""
    if not TV_LISTINGS:
        return 0
    fetch, pages, added = fetch or fetch_text, pages or TV_PAGES, 0
    for comp, url in pages.items():
        ms = [m for m in matches if m["comp"] == comp and not m.get("tbc")]
        if not ms:
            continue
        try:
            listings = parse_tv_page(fetch(url))
        except Exception as e:                                   # site down / blocked / changed: no lines, no failure
            print(f"  TV listings ({comp}): not read ({e})")
            continue
        n = 0
        for m in ms:
            note = tv_note_for(m, listings)
            if note and note not in m["desc"]:
                m["desc"] = f"{m['desc']} {note}"
                n += 1
        added += n
        print(f"  TV listings ({comp}): {len(listings)} fixtures read, {n} of {len(ms)} matches given a line")
        miss = [m["title"] for m in ms if tv_find(m, listings) is None and
                any(L["start"].date() == m["start"].astimezone(LONDON).date() for L in listings)]
        if miss:                                                  # on a listed date but no match found: name differences
            print(f"  TV listings ({comp}): no broadcaster found for: {', '.join(miss[:8])}")
    return added


# BBC and ITV (13 Nov 2026, user): any match on BBC or ITV gets "This match is also live on <channel>." (same style as the Prime line). Source:
# live-footballontv.com's "Live Football on BBC" / "Live Football on ITV" pages (same layout as the competition pages above, but they list
# EVERY competition, so they are applied to ALL matches). User's rules: channel names exactly as the site writes them (BBC One, BBC Two,
# ITV1, ITV4 ...); the MAIN broadcast channels only - BBC iPlayer / ITVX are named only when a match has NO main-channel listing; STV, STV Player,
# "BBC Sport Website", S4C, the REGIONAL channels (BBC Scotland, BBC Alba, BBC One NI, BBC One Wales), Sky, TNT and the rest are never mentioned. A match not listed gets nothing; a page that cannot be read is skipped.
FTA_PAGES = ["https://www.live-footballontv.com/live-football-on-bbc.html",
             "https://www.live-footballontv.com/live-football-on-itv.html"]
FTA_MAIN_RE = re.compile(r"^(BBC (One|Two|Three|Four)|BBC|ITV[1-4]?)$", re.I)      # only channels the users get over the air IN ENGLAND (user, 13 Nov): no BBC Scotland / Alba / One NI / One Wales, no S4C, no STV
FTA_PLAYERS = ("BBC iPlayer", "ITVX")


def free_to_air_note(m, listings):
    """'This match is also live on BBC Two.' for match m from the BBC / ITV listings, or '' (not listed / nothing we mention)."""
    if len(m.get("teams") or []) != 2:
        return ""
    h, a = (t.get("displayName") for t in m["teams"])
    main, players = [], []
    for L in listings:
        if abs((L["start"] - m["start"]).total_seconds()) > TV_TIME_TOLERANCE_MIN * 60:
            continue
        if _same_team(h, L["home"]) and _same_team(a, L["away"]):
            main += [c for c in L["channels"] if FTA_MAIN_RE.match(c) and c not in main]
            players += [c for c in L["channels"] if c in FTA_PLAYERS and c not in players]
    chs = main or players                                       # players only when there is no main channel
    if not chs:
        return ""
    names = chs[0] if len(chs) == 1 else ", ".join(chs[:-1]) + " and " + chs[-1]
    return TV_NOTE.format(chs=names)


def add_free_to_air(matches, pages=None, fetch=None):
    """Append the BBC / ITV sentence to every match listed on the BBC or ITV football pages. Never raises."""
    if not TV_LISTINGS:
        return 0
    fetch, listings = fetch or fetch_text, []
    for url in (pages or FTA_PAGES):
        try:
            listings += parse_tv_page(fetch(url))
        except Exception as e:                                   # site down / blocked / changed: no lines, no failure
            print(f"  BBC / ITV listings: {url.rsplit('/', 1)[-1]} not read ({e})")
    if not listings:
        return 0
    added = 0
    for m in matches:
        if m.get("tbc"):
            continue
        note = free_to_air_note(m, listings)
        if note and note not in m["desc"]:
            m["desc"] = f"{m['desc']} {note}"
            added += 1
    print(f"  BBC / ITV listings: {len(listings)} fixtures read, {added} of {len(matches)} matches given a line")
    return added


# SEVERAL WAYS TO WATCH (16 Nov 2026, user; widened 17 Nov 2026). A last pass, after the Prime / BBC / ITV lines. It adds the channels that show the
# match, read from the listings in our guides (the same on-air-at-kick-off test as Goal Rush: on air from kick-off + 20 to + 30 minutes and
# naming both teams). 17 Nov 2026 (user: "add to the description alternative channels that are showing the game to cover any provided streams that
# aren't working"): the channels are now the list in watch_channels.py (UK free-to-air, Irish, Sky Sports UK, TNT Sports UK, Premier Sports Ireland,
# Sky Sport NZ, Hub, Now Sports, Sony Ten, USA / CBS / NBC, TSN, Sportsnet - one place, shared with TEAMS_epg.py) and the sentence is added when
# the match is on ONE OR MORE of them: "This match is available on ITV1, Sky Sports Football and Hub Premier 2." BBC / ITV and Prime still come from
# their own sources (live-footballontv.com, Prime pages / LiveOnSat): their "also live on" sentences are folded into the same single sentence when
# anything else is found; with nothing else found they stay as they were. If watch_channels.py is missing the old sentences simply stay.
try:
    import watch_channels as _WC
except Exception as _e:                                   # never a failed run because of this
    _WC = None
    print(f"  NOTE: watch_channels.py not available ({_e}) - no 'available on' lines")
PLATFORM_NOTE = "This match is available on {chs}."
GOAL_RUSH_MAIN_NOTE = "It is also the main game on Goal Rush."      # added when Sky Sport 8 NZ is named on a Goal Rush slot match
_ALSO_LIVE_RE = re.compile(r"\s*This match is also live on ([^.]+?)\.")


def _split_names(text):
    return [x.strip() for x in re.split(r",\s*|\s+and\s+", text) if x.strip()]


UEFA_NOT_ON = {"UK.TNTSportsUltimate"}      # 3 Dec 2026 (user): never listed as an alternative channel for UEFA club-competition matches


def platforms_for(m, listings):
    """{family: [channel names]} of the watch_channels.CHANNELS that have match m on air at kick-off + 20 to 30 minutes in our guides."""
    ko = m["start"]
    h, a = (short_name(t.get("displayName")) for t in m["teams"])
    out = {}
    for cid, name, family in _WC.CHANNELS:
        if cid in UEFA_NOT_ON and m.get("comp") in UEFA_AD_HOC_COMPS:
            continue                                   # 3 Dec 2026 (user): UEFA matches are not shown on TNT Sports Ultimate
        for s, e, text in listings.get(cid, []):
            if not (s <= ko + timedelta(minutes=20) and e >= ko + timedelta(minutes=30)):
                continue
            txt = _norm(text)
            if any(x in txt for x in _aliases(h)) and any(x in txt for x in _aliases(a)):
                out.setdefault(family, []).append(name)
                break
    return out


_GENERIC_LAST = {"city", "united", "utd", "town", "county", "albion", "athletic", "rovers", "wanderers", "rangers", "hotspur", "wednesday", "villa",
                 "forest", "palace", "real", "club", "fc", "afc", "sc", "sporting", "rovers", "thistle", "academical", "athletic", "argyle", "stanley"}


def _last_word(name):
    """[' dortmund '] - the last word of a club name when it is distinctive (not 'City', 'United', 'Rovers' ...): the form the event titles use."""
    words = _norm(name).split()
    return [f" {words[-1]} "] if len(words) > 1 and len(words[-1]) > 3 and words[-1] not in _GENERIC_LAST else []


def live_desc(m):
    """Description of the 🔴 LIVE block (17 Nov 2026, user): 'LIVE from St. James' Park. Premier League (MW11). | <channels>'.
    The teams are in the title and the kick-off is past, so neither is repeated; the channel sentence(s) and any other note stay. Matches
    without the pieces (Goal Rush, idle channels ...) keep their own description."""
    core = m.get("_core")
    if not core or m.get("tbc") or core not in m["desc"]:
        return m["desc"]
    extras = " ".join(m["desc"].replace(core, "").split()).strip(" |")
    head = f"LIVE from {m['venue']}." if m.get("venue") else "LIVE."
    sub = m.get("sub", "")
    if m.get("uline"):
        sub = ""                                       # UEFA: the round line ("League Phase." / "Round of 16, 1st Leg.") replaces the secondary-title text here
    parts = [head, (sub if sub.endswith(".") else sub + ".") if sub else "", m.get("uline", "")]
    text = " ".join(p for p in parts if p)
    return text + (" | " + extras if extras else "")       # the channels come LAST after a "|" (18 Nov, user: swapped round)



def event_services_for_match(m, slots):
    """['Peacock', 'Stan Sport'] - the Paramount+ / Peacock / Stan Sport slots in the events guide that carry match m (both teams in the slot's
    title, kick-off within an hour). The SERVICE only, never the slot number (the two playlists number their slots differently)."""
    h, a = (short_name(t.get("displayName")) for t in m["teams"])
    ha, aa = _aliases(h) + _last_word(h), _aliases(a) + _last_word(a)      # event titles say "Dortmund" for Borussia Dortmund
    return _WC.event_services_for(m["start"], lambda title: (lambda t: any(x in t for x in ha) and any(x in t for x in aa))(_norm(title)), slots)


def add_platform_summary(matches, listings=None, slots=None):
    """One 'This match is available on A, B and C.' sentence for every match that is on a channel in watch_channels.CHANNELS. A match with NO or only ONE
    such channel is also looked up in the events guide (17 Nov 2026, user): "... It is also available on Peacock and Stan Sport." (one other channel) or
    "This match is available on Peacock and Stan Sport." (none). Never raises."""
    if _WC is None:
        return 0
    try:
        if listings is None:
            listings = _WC.load_listings(sport_root=_sport_guide_root())
    except Exception as e:
        print(f"  Channel listings not read ({e}) - no 'available on' lines")
        return 0
    try:
        if slots is None:
            slots = _WC.load_event_slots()
    except Exception as e:
        print(f"  Events guide not read ({e}) - no event-stream services named")
        slots = []
    changed = on_guide = on_events = 0
    pl_slot = {}                                                         # Premier League kick-offs per time (Goal Rush slots have GOAL_RUSH_MIN or more)
    for m in matches:
        if m.get("comp") == GOAL_RUSH_COMP and not m.get("tbc"):
            pl_slot[m["start"]] = pl_slot.get(m["start"], 0) + 1
    for m in matches:
        if m.get("tbc") or len(m.get("teams") or []) != 2:
            continue
        fams = {}
        for g in _ALSO_LIVE_RE.findall(m["desc"]):                       # the BBC / ITV and Prime sentences already added
            for n in _split_names(g):
                fam = "fta" if (FTA_MAIN_RE.match(n) or n in FTA_PLAYERS) else "prime"
                if n not in fams.setdefault(fam, []):
                    fams[fam].append(n)
        found = platforms_for(m, listings)
        on_guide += bool(found)
        for fam, names in found.items():
            for n in names:
                if n not in fams.setdefault(fam, []):
                    fams[fam].append(n)
        on_goal_rush_ch = any(n in _WC.GOAL_RUSH_CHANNEL_NAMES for ns in fams.values() for n in ns)      # BEFORE order_names drops Hub Premier 1 / Sky Sport 8 NZ
        names = _WC.order_names(fams)
        services = event_services_for_match(m, slots) if (slots and len(names) <= 1) else []
        if any(n in ("USA Network", "NBC") for n in names):           # Peacock then only carries the Spanish-language duplicate (user)
            services = [x for x in services if x != "Peacock"]
        on_events += bool(services)
        if not found and len(fams) < 2 and not services:
            continue                                                     # nothing new: the old single sentence (if any) stays
        parts = []
        if names:
            parts.append(PLATFORM_NOTE.format(chs=_WC.join_names(names)))
        if services:
            parts.append(("It is on {chs} too." if names else "This match is available on {chs}.").format(chs=_WC.join_names(services)))
        if (on_goal_rush_ch and m.get("comp") == GOAL_RUSH_COMP and pl_slot.get(m["start"], 0) >= GOAL_RUSH_MIN):
            parts.append(GOAL_RUSH_MAIN_NOTE)                              # 10 Dec 2026 (user): Sky Sport 8 NZ and Hub Premier 1 show the Goal Rush main game
        desc = _ALSO_LIVE_RE.sub("", m["desc"]).rstrip()
        m["desc"] = f"{desc} | {' '.join(parts)}" if desc else " ".join(parts)          # the match is already in the title: the stadium and kick-off come FIRST, the channels LAST after a "|" (18 Nov, user)
        changed += 1
    print(f"  Several ways to watch: {on_guide} matches on a channel in our guides, {on_events} on a Paramount+ / Peacock / Stan Sport slot, "
          f"{changed} given an 'available on' line")
    return changed


LOS_FILE = "liveonsat_fixtures.json"          # written by the LiveOnSat workflow, same repo folder as this script
LOS_URL = "https://raw.githubusercontent.com/Clummo202020/epg/main/liveonsat_fixtures.json"
WTM_PRIME_URL = "https://www.wheresthematch.com/live-football-on-amazon/"     # every football match on Amazon Prime Video (UK)
PRIME_COMPS = {"UEFA Champions League": "UEFA Champions League"}    # our competition -> competition name on the sources.
# 17 Nov 2026 (user): "any matches/events that cost extra are not to be listed" - "UEFA Nations League" (pay-per-view on Prime) was here; removed
PRIME_CHANNEL = "Prime Video UK"              # LiveOnSat names it "Prime Video UK PPV"


def load_los_data():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), LOS_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return json.loads(fetch_text(LOS_URL))


def parse_wtm_prime(html_text):
    """[(start UTC, home, away, competition)] for every Amazon Prime Video row on wheresthematch.com's Prime football page
    (times on the page are UK time)."""
    import html as _html
    out = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", html_text, re.S):
        if 'class="fixture-details"' not in row or "Amazon Prime" not in row:
            continue
        ft = re.search(r'<span class="fixture">(.*?)</span><span class="fixture-comp">', row, re.S)
        cp = re.search(r'<span class="fixture-comp">.*?<a [^>]*>(.*?)</a>', row, re.S)
        dt_ = re.search(r'class="start-details"><span>[A-Za-z]+\s+(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+)\s+(\d{4})</span>'
                        r'.*?<em>(\d{1,2}):(\d{2})</em>', row, re.S)
        if not (ft and cp and dt_):
            continue
        teams = re.split(r"\s+v\s+", _html.unescape(re.sub(r"<[^>]+>", "", ft.group(1))).strip(), maxsplit=1)
        if len(teams) != 2:
            continue
        try:
            d = datetime.strptime(f"{dt_.group(1)} {dt_.group(2)} {dt_.group(3)}", "%d %B %Y").date()
        except ValueError:
            continue
        start = datetime(d.year, d.month, d.day, int(dt_.group(4)), int(dt_.group(5)), tzinfo=LONDON).astimezone(timezone.utc)
        out.append((start, teams[0].strip(), teams[1].strip(), _html.unescape(re.sub(r"<[^>]+>", "", cp.group(1))).strip()))
    return out


def prime_from_liveonsat(data):
    """[(start UTC, home, away, competition)] for LiveOnSat fixtures listed on Prime Video UK."""
    out = []
    for f in ((data or {}).get("football") or {}).get("fixtures") or []:
        if any(PRIME_CHANNEL in c for c in f.get("ch") or []):
            try:
                out.append((parse_espn_time(f["start"]), f.get("a") or "", f.get("b") or "", f.get("comp") or ""))
            except (KeyError, ValueError):
                pass
    return out


def add_prime(matches, wtm_html=None, los_data=None):
    """Append "This match is also live on Amazon Prime Video." to every PRIME_COMPS match CONFIRMED on Prime Video by either
    source (wheresthematch.com's Prime page, LiveOnSat): same kick-off within TV_TIME_TOLERANCE_MIN minutes, both teams.
    A match not confirmed gets nothing; a source that cannot be read is skipped. Never raises."""
    if not TV_LISTINGS:
        return 0
    ms = [m for m in matches if m["comp"] in PRIME_COMPS and not m.get("tbc") and len(m.get("teams") or []) == 2]
    if not ms:
        return 0
    sources = []
    try:
        sources.append(("wheresthematch.com", parse_wtm_prime(wtm_html if wtm_html is not None else fetch_text(WTM_PRIME_URL))))
    except Exception as e:
        print(f"  Prime Video (wheresthematch.com): not read ({e})")
    try:
        sources.append(("LiveOnSat", prime_from_liveonsat(los_data if los_data is not None else load_los_data())))
    except Exception as e:
        print(f"  Prime Video (LiveOnSat): not read ({e})")
    confirmed = {}                                   # id(match) -> True
    for name, rows in sources:
        n = 0
        for m in ms:
            h, a = (t.get("displayName") for t in m["teams"])
            for start, fh, fa, comp in rows:
                if comp and PRIME_COMPS[m["comp"]].lower() not in comp.lower():
                    continue
                if abs((start - m["start"]).total_seconds()) > TV_TIME_TOLERANCE_MIN * 60:
                    continue
                if _same_team(h, fh) and _same_team(a, fa):
                    confirmed[id(m)] = True
                    n += 1
                    break
        print(f"  Prime Video ({name}): {len(rows)} fixtures listed, {n} of {len(ms)} matches confirmed")
    added = 0
    note = TV_NOTE.format(chs=TV_RENAME.get("Amazon Prime Video", "Amazon Prime Video"))
    for m in ms:
        if confirmed.get(id(m)) and note not in m["desc"]:
            m["desc"] = f"{m['desc']} {note}"
            added += 1
    return added


UEFA_AD_HOC_NOTE = "Also check the UEFA Competitions channels below for ad-hoc streams."      # 3 Dec 2026 (user): was "... section for ..."
UEFA_AD_HOC_COMPS = ["UEFA Champions League", "UEFA Europa League", "UEFA Conference League"]        # 23 Nov 2026 (user): Champions, Europa and Conference League matches


def add_uefa_note(matches):
    """Append UEFA_AD_HOC_NOTE as the LAST sentence of every Champions / Europa / Conference League match description (after the channel sentences). Never raises."""
    n = 0
    for m in matches:
        if m.get("comp") in UEFA_AD_HOC_COMPS and UEFA_AD_HOC_NOTE not in m["desc"]:
            m["desc"] = f"{m['desc'].rstrip()} {UEFA_AD_HOC_NOTE}"
            n += 1
    print(f"  UEFA Competitions pointer added to {n} UEFA club-competition matches")
    return n


def find_main_game(ms, listings):
    """The slot match a GOAL_RUSH_MAIN_FROM channel shows live at kick-off, or None."""
    ko = ms[0]["start"]
    on_air = [t for a, b, t in listings
              if a <= ko + timedelta(minutes=20) and b >= ko + timedelta(minutes=30)]
    for text in on_air:
        txt = _norm(text)
        for m in ms:
            h, a = (short_name(t.get("displayName")) for t in m["teams"])
            if any(x in txt for x in _aliases(h)) and any(x in txt for x in _aliases(a)):
                return m
    return None


def slot_channel(matches, comps, chan_id, name, title, desc, live_title=None, early_minutes=0):
    """A general "streams are live at match time" channel: the same title and
    description throughout, split at the kick-off times of every match in
    `comps` (one block per kick-off time, never overlapping); match blocks get
    live_title if given. No secondary title."""
    slots = {}
    for m in matches:
        if m["comp"] in comps and not m.get("tbc"):
            slots.setdefault(m["start"], []).append(m)
    starts = sorted(slots)
    shows = []
    for i, start in enumerate(starts):
        ms = slots[start]
        ko = start.astimezone(LONDON)
        label = ms[0]["comp"] if len({m["comp"] for m in ms}) == 1 else name
        stop = max(m["stop"] for m in ms)
        early = timedelta(minutes=early_minutes)     # go LIVE a little before kick-off
        if i + 1 < len(starts):
            stop = min(stop, starts[i + 1] - early)  # never overlap the next slot
        shows.append({
            "comp": label, "title": label, "sub": "", "desc": desc,
            "start": start - early, "stop": stop,
            "when": f"{ko:%a %d %b}, {ko:%H:%M}", "teams": [], "tbc": False,
            "fixed_title": title, "fixed_desc": desc,
            "filler_sub": "", "live_sub": "",          # no secondary title
            "live_title": live_title or title,         # match blocks only
        })
    return (chan_id, name, None, shows)


def uefa_channel(matches, suffix):
    chan = slot_channel(matches, UEFA_COMPETITIONS, f"{UEFA_CHANNEL_ID}{suffix}",
                        UEFA_CHANNEL_NAME, UEFA_CHANNEL_TITLE, UEFA_CHANNEL_DESC,
                        live_title=f"🔴 LIVE – {UEFA_CHANNEL_TITLE}",
                        early_minutes=MATCH_EARLY_MINUTES)
    if chan[3]:
        if not chan[3][-1].get("filler_only"):      # after the last UEFA kick-off of the window: say so, to the end
            chan[3][-1]["tail"] = (f"No further UEFA match listed in the next {FIXTURE_WINDOW_DAYS} days", NO_MATCH_SUB,
                                   f"No further UEFA club competition match is listed in the next {FIXTURE_WINDOW_DAYS} days. "
                                   "This channel updates as soon as a match is added.", UEFA_CHANNEL_NAME)
        return chan
    # No UEFA kick-offs in range: UEFA_IDLE_HOURS of plain blocks so the channel isn't empty
    now = datetime.now(LONDON)
    t = now.replace(minute=0, second=0, microsecond=0)
    t -= timedelta(hours=t.hour % DUMMY_HOURS)          # align to 00:00, 02:00 ...
    shows = []
    while t < now + timedelta(hours=UEFA_IDLE_HOURS):
        stop = t + timedelta(hours=DUMMY_HOURS)
        shows.append({
            "comp": UEFA_CHANNEL_NAME, "title": UEFA_CHANNEL_TITLE, "sub": "",
            "desc": UEFA_CHANNEL_DESC, "start": t.astimezone(timezone.utc),
            "stop": stop.astimezone(timezone.utc), "when": "", "teams": [], "tbc": False,
            "live_sub": "", "not_live": True,
        })
        t = stop
    return (chan[0], chan[1], chan[2], shows)


# Sky Sports+ (30 Oct 2026): ONE guide channel for all the user's Sky Sports+ 1-40 streams (they share it).
# Blocks at every EFL / Carabao Cup kick-off time that Sky Sports+ can show in the UK (not Saturday 14:45-17:15 -
# the 3pm blackout; Sky's deal streams every EFL match outside it, the main-channel picks on Sky Sports itself), each listing that slot's matches; the time before a slot says what's coming up.
# 30 Oct 2026 (evening): matches listed on a main Sky Sports UK channel in the SPORT guide (SKYPLUS_MAIN_CHANNELS)
# are left out, and kick-offs that overlap (Fri 19:45 + 20:00) share ONE block, so an earlier match no longer
# disappears from the guide when a later kick-off starts (Newport v Chesterfield, Fri 30 Oct).
SKYPLUS_CHANNEL = True
SKYPLUS_ID = "SkySportsPlus3.live"   # 9 Nov 2026 (user): new id so PlaylistLabs drops the held blocks that still list Nations League (was SkySportsPlus2.live, 30 Oct SkySportsPlus.live)
SKYPLUS_NAME = "Sky Sports+ streams"
# 9 Nov 2026 (user): the Nations League is NOT on Sky Sports+ in the UK - the non-home-nation ties are on Prime Video UK (PPV)
# and England / Wales / Scotland / N. Ireland on ITV / BBC (LiveOnSat + press agree) - so it is no longer listed here; the
# per-country .NationsLge channels list every match. (SKYPLUS_NL_* below are now unused; put "UEFA Nations League" back to restore.)
SKYPLUS_COMPS = ["Championship", "League One", "League Two", "Carabao Cup"]
SKYPLUS_EFL = ["Championship", "League One", "League Two", "Carabao Cup"]
STREAMS_SHORT = {"UEFA Nations League": "Nations League",    # shorter names in titles/descriptions
                 "UEFA Champions League": "Champions League", "UEFA Europa League": "Europa League",
                 "UEFA Conference League": "Conference League"}   # Europa / Conference added 8 Dec 2026 (Setanta blocks)
# Nations League (30 Oct 2026): the streams show the bigger matches, so only League A ties (both teams below,
# the 2026-27 League A) are listed - minus the home nations (England/Wales on ITV/BBC, not Sky). Update the
# list for each new Nations League season (League A changes with promotion/relegation).
SKYPLUS_NL_TEAMS = {"portugal", "spain", "france", "germany", "italy", "netherlands", "denmark", "croatia",
                    "serbia", "belgium", "england", "norway", "wales", "czechia", "czech republic", "greece",
                    "turkiye", "turkey"}
SKYPLUS_NL_SKIP = {"england", "wales", "scotland", "northern ireland"}
SKYPLUS_MAIN_CHANNELS = [            # SPORT guide ids; a match live on any of these is not on the streams
    "UK.SkySportsMainEvent", "UK.SkySportsFootball", "UK.SkySportsPremierLeague", "UK.SkySportsAction",
    "UK.SkySportsMix", "UK.SkySportsPlus", "UK.SkySportsCricket", "UK.SkySportsGolf",
    "UK.SkySportsTennis", "UK.SkySportsF1", "UK.SkySportsNFL", "UK.SkySportsRacing", "UK.SkySportsBoxOffice",
    "UK.SkySportsMainEvent4K", "UK.SkySportsF14K", "UK.SkySportsUHD1", "UK.SkySportsUHD2",
]
SKYPLUS_IDLE = ("Sky Sports+ streams carry every EFL match not shown on the main Sky Sports channels "
                "(Championship, League One, League Two and the Carabao Cup), plus international football, tennis, darts, "
                "golf, NFL and more. Each event is on its own stream - scroll the Sky Sports+ channels "
                "to find it.\n\n(There are no Saturday 3pm kick off matches broadcast in the UK. Try Paramount+ or the EFL Categories)")   # 15 Nov 2026 (user): was "No Saturday 3pm football in the UK."


def on_main_sky(m, listings):
    """The main Sky Sports channel showing match m live (from the SPORT guide), or None."""
    ko = m["start"]
    h, a = (short_name(t.get("displayName")) for t in m["teams"])
    ha, aa = _aliases(h), _aliases(a)
    for ch, s, e, text in listings:
        if s <= ko + timedelta(minutes=15) and e >= ko + timedelta(minutes=30):   # on air at kick-off
            txt = _norm(text)
            if any(x in txt for x in ha) and any(x in txt for x in aa):
                return ch
    return None


def skyplus_channel(matches):
    """(id, name, None, shows) for the Sky Sports+ streams, or None when no slots."""
    listings = load_guide_listings(SKYPLUS_MAIN_CHANNELS)
    if not listings:
        print("  Sky Sports+: no main Sky Sports listings in the SPORT guide - no matches left out")
    else:
        last = max(e for _, _, e, _ in listings).astimezone(LONDON)
        print(f"  Sky Sports+: main Sky Sports listings up to {last:%a %d %b %H:%M}")
    kept = []
    for m in matches:
        if m["comp"] not in SKYPLUS_COMPS or m.get("tbc"):
            continue
        if m["comp"] == "UEFA Nations League":
            sides = {_norm(short_name(t.get("displayName"))).strip() for t in m["teams"]}
            if not sides <= SKYPLUS_NL_TEAMS or sides & SKYPLUS_NL_SKIP:
                continue                               # not a League A tie, or a home nation (ITV/BBC)
        ko = m["start"].astimezone(LONDON)
        hm = ko.hour * 60 + ko.minute
        if ko.weekday() == 5 and 14 * 60 + 45 <= hm < 17 * 60 + 15:
            continue                                   # Saturday 14:45-17:15 UK blackout
        ch = on_main_sky(m, listings) if listings else None
        if ch:
            print(f"  Sky Sports+: {m['title']} ({ko:%a %d %b %H:%M}) is on {ch} - left out")
            continue
        kept.append(m)

    return streams_channel(kept, SKYPLUS_ID, SKYPLUS_NAME, "Sky Sports+", "the Sky Sports+ streams",
                           SKYPLUS_COMPS, SKYPLUS_IDLE, efl_label=True)


def streams_channel(kept, chan_id, name, label, where, comps_order, idle, efl_label=False, ko_words=None, tail=None, comp_in_title=True, extra=None):
    """(id, name, None, shows) for a shared event-streams channel (Sky Sports+, Setanta), or None.
    One block per kick-off time; kick-offs that overlap share ONE block (so an earlier match doesn't vanish when
    a later one starts); the time before a block says what's coming up.
    ko_words = (one, many) wording for "kick-off(s)"; tail = (one-match, many-matches) closing sentence that follows the
    matches on the same line (Setanta, 3 Nov 2026). Without them: "kick-off(s)" and the long `idle` text after a blank line."""
    early = timedelta(minutes=MATCH_EARLY_MINUTES)
    groups = []
    for m in sorted(kept, key=lambda m: m["start"]):
        if groups and m["start"] - early < max(x["stop"] for x in groups[-1]):
            groups[-1].append(m)
        else:
            groups.append([m])

    shows = []
    for i, ms in enumerate(groups):
        start = min(m["start"] for m in ms)
        ko = start.astimezone(LONDON)
        kos = sorted({m["start"] for m in ms})
        parts = []
        for k in kos:
            at = [m for m in ms if m["start"] == k]
            comps = []
            for c in comps_order:
                games = sorted(m["title"] for m in at if m["comp"] == c)
                if games:
                    comps.append((f"{STREAMS_SHORT.get(c, c)}: " if comp_in_title else "") + ", ".join(games))
            parts.append((k, ". ".join(comps)))
        n = len(ms)
        ko_word = (ko_words[0] if n == 1 else ko_words[1]) if ko_words else f"kick-off{'s' if n != 1 else ''}"
        closing = (" " + (tail[0] if n == 1 else tail[1])) if tail else "\n\n" + idle
        if extra and tail and {m["comp"] for m in ms} == extra[0]:
            closing += " " + extra[1]                  # Setanta (8 Dec 2026, user): the stadium-sound line only on Champions League blocks
        if len(kos) == 1:
            desc = ((f"{ko:%a %d %b}, {ko:%H:%M} {ko_word} on {where} - " if comp_in_title else f"{ko:%a %d %b}, {ko:%H:%M} {ko_word}: ")      # Premier League+ (18 Nov, user): no "on the Premier League+ streams - Premier League"
                    + parts[0][1] + "." + closing)
        else:
            desc = ((f"{ko:%a %d %b} on {where} - " if comp_in_title else f"{ko:%a %d %b}: ")
                    + " ".join(f"{k.astimezone(LONDON):%H:%M}: {txt}." for k, txt in parts)
                    + closing)
        cs = {m["comp"] for m in ms}
        what = (STREAMS_SHORT.get(ms[0]["comp"], ms[0]["comp"]) if len(cs) == 1
                else "EFL" if efl_label and cs <= set(SKYPLUS_EFL) else "Football")
        count = f"{n} match{'es' if n != 1 else ''}"
        stop = max(m["stop"] for m in ms)
        if i + 1 < len(groups):
            stop = min(stop, min(m["start"] for m in groups[i + 1]) - early)
        shows.append({
            "comp": what, "title": what, "sub": "", "desc": desc,
            "start": start - early, "stop": stop, "when": f"{ko:%a %d %b}, {ko:%H:%M}", "teams": [], "tbc": False,
            "fixed_title": (f"{label} - next: {what}, {ko:%a %H:%M} ({count})" if comp_in_title      # comp_in_title=False (Premier League+, 18 Nov, user): "Premier League+ - next: Sat 3pm (5 matches)"
                            else f"{label} - next: {ko:%a %H:%M} ({count})"),
            "fixed_desc": desc, "filler_sub": "", "live_sub": "",
            "live_title": (f"🔴 LIVE - {label}: {what} ({count})" if comp_in_title      # comp_in_title=False (Premier League+, 18 Nov, user): "🔴 LIVE - Premier League+: 5 matches"
                           else f"🔴 LIVE - {label}: {count}"),
        })
    if shows:                                  # after the last block: the idle text to the end of the window
        shows[-1]["tail"] = ("Live at event time only.", "", idle, "Sports")   # 9 Nov (user): the channel's own description again
    return (chan_id, name, None, shows) if shows else None


# Setanta Sports (30 Oct 2026): ONE guide channel for the user's "Setanta | Event 1-40" streams (group "Setanta
# Sports PPV"), built like the Sky Sports+ one: a block at every Premier League / Champions League kick-off, listing
# that slot's matches. Setanta is not a UK service, so there is no 3pm blackout and nothing is left out. Add more
# competitions from COMPETITIONS to SETANTA_COMPS if wanted (e.g. "UEFA Europa League", "La Liga").
SETANTA_CHANNEL = True
SETANTA_ID = "SetantaSportsPPV.w9pc"      # 8 Dec 2026 (user): new id so PlaylistLabs loads the new blocks (was SetantaSportsPPV.t6n2, 21 Nov; SetantaSportsPPV.live, 9 Nov; SetantaSports.live before)
SETANTA_NAME = "Setanta Sports streams"
SETANTA_COMPS = ["Premier League", "UEFA Champions League", "UEFA Europa League", "UEFA Conference League"]   # 21 Nov 2026 (user): Champions League dropped (rights differ by country); 8 Dec 2026 (user): UEFA matches are back, but ONLY those with an English club or between two big clubs (see setanta_uefa_ok); the block before each kick-off names the next matches, so a UEFA night is announced after the last Premier League match and the Premier League after the last UEFA match
# UEFA matches shown on the Setanta channel (8 Dec 2026, user: "only list those involving English teams and any matchup between other big teams").
# English = a club from the English leagues (CLUB_LEAGUE) or one of the 20 Premier League clubs by name; big = both sides in SETANTA_BIG_CLUBS (ESPN names, accents and case ignored). The list is a judgement call - add / remove clubs here.
SETANTA_ENGLISH = {"Arsenal", "Aston Villa", "Bournemouth", "Brentford", "Brighton & Hove Albion", "Chelsea", "Coventry City", "Crystal Palace",
                   "Everton", "Fulham", "Hull City", "Ipswich Town", "Leeds United", "Liverpool", "Manchester City", "Manchester United",
                   "Newcastle United", "Nottingham Forest", "Sunderland", "Tottenham Hotspur"}
SETANTA_BIG_CLUBS = {"Real Madrid", "Barcelona", "Atletico Madrid", "Bayern Munich", "Borussia Dortmund", "Bayer Leverkusen",
                     "Paris Saint-Germain", "Marseille", "Lyon", "AS Monaco", "Internazionale", "AC Milan", "Juventus", "Napoli", "AS Roma",
                     "Celtic"}   # 8 Dec 2026 (user): Galatasaray, Fenerbahce, Besiktas, Club Brugge, Olympiacos, Shakhtar, Red Star, Leipzig, Benfica, Porto, Sporting, Ajax, PSV, Feyenoord and Atalanta are NOT big clubs for this list


def _setanta_key(name):
    return re.sub(r"[^a-z0-9& ]+", "", unicodedata.normalize("NFKD", (name or "")).encode("ascii", "ignore").decode().lower()).strip()


def setanta_uefa_ok(m):
    """a UEFA match for the Setanta channel: an English club in it, or two big clubs"""
    teams = m.get("teams") or []
    english = {_setanta_key(n) for n in SETANTA_ENGLISH}
    big = {_setanta_key(n) for n in SETANTA_BIG_CLUBS}
    names = [_setanta_key(t.get("displayName")) for t in teams]
    is_eng = [(n in english) or (CLUB_LEAGUE.get(str(t.get("id", ""))) in ENGLISH_LEAGUES) for n, t in zip(names, teams)]
    return any(is_eng) or (len(names) == 2 and all(n in big for n in names))
SETANTA_IDLE = ("Setanta Sports event streams carry Premier League and UEFA Champions League football, plus Bundesliga, Bundesliga 2, "
                "La Liga, Serie A, Ligue 1, EFL Cup, NBA, EuroLeague Basketball, NHL, Formula 1, Formula E, NASCAR, UFC, PFL, "
                "Bellator MMA and tennis. Each event is on its own stream - scroll the Setanta channels to find it.")   # 21 Nov 2026 (user): a mention only - scheduled blocks are Premier League only
# Closing sentence of every Setanta match description (Premier League and European matchdays alike):
# "Tue 03 Nov, 20:00 KO's on the Setanta Sports streams - Champions League: A v B, C v D. Each match is on its own stream - ..."
SETANTA_SOUND = "Most streams offer stadium sound only with no commentary."      # 8 Dec 2026 (user): Champions League blocks only
SETANTA_TAIL = ("This match is on its own stream - scroll the Setanta Event channels to find it. ",
                "Each match is on its own stream - scroll the Setanta Event channels to find it.")


def setanta_channel(matches):
    """(id, name, None, shows) for the Setanta Sports streams, or None when no matches."""
    kept = [m for m in matches if m["comp"] in SETANTA_COMPS and not m.get("tbc")
            and (m["comp"] not in UEFA_COMPETITIONS or setanta_uefa_ok(m))]
    return streams_channel(kept, SETANTA_ID, SETANTA_NAME, "Setanta", "the Setanta Sports streams",
                           SETANTA_COMPS, SETANTA_IDLE, ko_words=("KO", "KO's"), tail=SETANTA_TAIL,
                           extra=({"UEFA Champions League"}, SETANTA_SOUND))


# Premier League+ (31 Oct 2026): ONE guide channel for the "Premier League+ 1-10" streams (both playlists), built like
# the Setanta one: a block at every Premier League kick-off listing that slot's matches. Nothing is filtered (no 3pm
# blackout). New id PremierLeaguePlus.live.
# SWITCHED OFF 31 Oct 2026 (the user deleted the Premier League+ rows from both playlists); SWITCHED BACK ON 18 Nov 2026 (user: new Premier League+ category, linked to PremierLeaguePlus.live).
# One-off listings (21 Nov 2026, user): a single match on its own channel with its own id (random 4-character token). Shown as
# "Next Match: A v B (Tue 24 Nov, 1pm)" until 10 minutes before kick-off, "LIVE: A v B" for the match, then the idle text. Add a row to ONE_OFFS;
# remove it after the match (the channel then disappears from the guide).
ONE_OFFS = [
]
# (previous row, removed 12 Dec 2026) (user): Tyson Fury vs Anthony Joshua (FuryJoshua.ceg5, Netflix) - the event was over.
# (previous row, removed 30 Nov 2026) (user): the Arsenal U19 v Dortmund U19 row (ArsenalU19DortmundU19.p5w2, Tue 24 Nov) is removed - the match was over.
#   Row format, for the next one: {"id": "<Name>.<token>", "name": "A v B", "comp": "UEFA Youth League", "title": "A v B",
#   "kickoff": (2026, 11, 24, 13, 0), "minutes": 120, "on": "TNT Sports 2", "where": "Meadow Park"}


def one_off_channel(o):
    """(id, name, None, shows) for one ONE_OFFS row"""
    ko = datetime(*o["kickoff"], tzinfo=LONDON)
    early = timedelta(minutes=MATCH_EARLY_MINUTES)
    when = f"{ko:%a %d %b}, {ko:%H:%M}"
    when12 = f"{ko:%a %d %b}, {ko.hour % 12 or 12}{'' if ko.minute == 0 else f':{ko.minute:02d}'}{'am' if ko.hour < 12 else 'pm'}"
    desc = f"{o['comp']}: " + (f"{o['stakes']}. " if o.get("stakes") else "") + f"{o['title']}" + (f" at {o['where']}" if o.get("where") else "") + "." + ("" if o.get("no_on_line") else f" Live on {o['on']}.") + ("" if o.get("no_start_line") else f" Starts {when12} UK time.") + (f" {o['note']}" if o.get("note") else "")
    idle = f"{o['comp']}: {o['title']} was live on {o['on']}."
    show = {"comp": o["comp"], "title": o["title"], "sub": o["comp"], "desc": desc, "start": ko - early, "stop": ko + timedelta(minutes=o["minutes"]),
            "when": when, "teams": [], "tbc": False,
            "fixed_title": f"{o.get('lead', 'Next Match')}: {o['title']} ({when12})",
            "fixed_desc": desc, "filler_sub": o.get("stakes") or o["comp"], "live_sub": o.get("stakes") or o["comp"], "live_title": f"🔴 LIVE: {o['title']}"}
    show["tail"] = ("This event has now ended.", "", idle, "Sports")      # 11 Dec 2026 (user): was "Live at event time only."
    before = o.get("before")
    if not before:
        return (o["id"], o["name"], None, [show])
    show["start"] = datetime(*o["main_kickoff"], tzinfo=LONDON) - early
    # 11 Dec 2026 (user): listings for the undercard and then the main card, each LIVE from 10 min before its start, then the main event.
    main_start = show["start"]
    shows = []
    for i, bl in enumerate(before):
        st = datetime(*bl["start"], tzinfo=LONDON) - early
        en = (datetime(*before[i + 1]["start"], tzinfo=LONDON) - early) if i + 1 < len(before) else main_start
        blk = dict(show, start=st, stop=en, live_title=bl["live_title"], live_sub=bl["live_sub"], live_desc=bl["live_desc"])
        blk.pop("tail")
        shows.append(blk)
    show["live_desc"] = desc
    return (o["id"], o["name"], None, shows + [show])


PLPLUS_CHANNEL = False      # 21 Nov 2026 (user): the Premier League+ category was removed from the playlists; set True to bring the channel back (id unchanged)
PLPLUS_ID = "PremierLeaguePlus2.live"      # 18 Nov 2026 (user): new id so PlaylistLabs loads fresh blocks (was PremierLeaguePlus.live)
PLPLUS_NAME = "Premier League+ streams"
PLPLUS_COMPS = ["Premier League"]
PLPLUS_IDLE = ("Premier League+ broadcasts Premier League matches. This is a streaming service so there is no TV Guide. "      # 18 Nov 2026 (user's wording)
               "Scroll the Premier League+ channels to find the game you want.")


def plplus_channel(matches):
    """(id, name, None, shows) for the Premier League+ streams, or None when no matches."""
    kept = [m for m in matches if m["comp"] in PLPLUS_COMPS and not m.get("tbc")]
    return streams_channel(kept, PLPLUS_ID, PLPLUS_NAME, "Premier League+", "the Premier League+ streams",
                           PLPLUS_COMPS, PLPLUS_IDLE, comp_in_title=False)


# MonoMax Premier League (8 Dec 2026, user): Thai streaming service, category "MonoMax Premier League", rows "Monomax 1-5 Premier League". ONE guide channel
# for all five rows, built like Premier League+ (a block at every Premier League kick-off listing that slot's matches; no 3pm blackout, not a UK service).
# Which match is on which stream is not known, so there is no TV guide per stream. New id family token g4xr (checked against all our guides).
MONOMAX_CHANNEL = True
MONOMAX_ID = "MonoMaxPremierLeague.g4xr"
MONOMAX_NAME = "MonoMax Premier League streams"
MONOMAX_COMPS = ["Premier League"]
MONOMAX_IDLE = ("MonoMax Premier League broadcasts Premier League matches. This is a streaming service from Thailand so there is no TV Guide. "
                "Commentary is in English. Scroll the MonoMax Premier League channels to find the game you want.")


def monomax_channel(matches):
    """(id, name, None, shows) for the MonoMax Premier League streams, or None when no matches."""
    kept = [m for m in matches if m["comp"] in MONOMAX_COMPS and not m.get("tbc")]
    return streams_channel(kept, MONOMAX_ID, MONOMAX_NAME, "MonoMax Premier League", "the MonoMax Premier League streams",
                           MONOMAX_COMPS, MONOMAX_IDLE, comp_in_title=False)


# Premier League Live (19 Dec 2026, user): the provider's ad hoc "EPL 01 ... EPL nn" event streams (Main IPTV, category "Premier League Live"; names change,
# e.g. "EPL 02: 15:00 Manchester City vs Hull City"). ONE shared guide channel for all of them, built like MonoMax (a block at every Premier League kick-off
# naming that slot's matches, red-ball LIVE title, "next:" filler before each slot). Which match is on which stream is not known to the guide, so the
# description lists every match in the slot. Not a UK service, so no 3pm blackout. New id family token pl8x (checked against all our guides, 0 hits).
PLLIVE_CHANNEL = True
PLLIVE_ID = "PremierLeagueLive.pl8x"
PLLIVE_NAME = "Premier League Live streams"
PLLIVE_COMPS = ["Premier League"]
PLLIVE_IDLE = ("Premier League Live streams are added by the provider for each Premier League match and change from game to game. "
               "There is no TV Guide for each stream. Scroll the Premier League Live channels to find the game you want.")


def pllive_channel(matches):
    """(id, name, None, shows) for the Premier League Live streams, or None when no matches."""
    kept = [m for m in matches if m["comp"] in PLLIVE_COMPS and not m.get("tbc")]
    return streams_channel(kept, PLLIVE_ID, PLLIVE_NAME, "Premier League Live", "the Premier League Live streams",
                           PLLIVE_COMPS, PLLIVE_IDLE, comp_in_title=False)



# PPV Events (12 Dec 2026, user): ONE generic guide channel shared by all the "PPV Events" streams (no per-event listings). New id token w3jv.
PPV_CHANNEL = True
PPV_ID = "PPVEvents.w3jv"
PPV_NAME = "PPV Events streams"
PPV_TITLE = "Pay Per View Event"
PPV_DESC = ("Pay Per View events are live at event time only. "
            "Scroll the PPV Events channels to find the event you want.")


# Coupang Play (20 Nov 2026, user): South Korean streaming service showing Premier League matches (LiveOnSat lists
# "Coupang Play OTT" on every Premier League fixture). ONE guide channel, built like Premier League+: a block at every
# Premier League kick-off listing that slot's matches; no 3pm blackout (not a UK service). New id CoupangPlay.m3zt (token like the other .x8vn / .4mwd ids).
COUPANG_CHANNEL = False   # 3 Dec 2026 (user): Coupang Play removed from the playlists - channel dropped from the guide (set True to bring it back)
COUPANG_LIST_MATCHES = True    # 23 Nov 2026 (user: "Make the Coupang change"): Premier League matches listed like Setanta, with a closing sentence saying each match is on its own Coupang Event stream, AND the Coupang info text kept in every block. (22 Nov: was False - listing a match alone was confusing next to Coupang Event 1 showing a Bundesliga match)
COUPANG_ID = "CoupangPlay.q6vd"      # 20 Nov 2026 (user): wording changed after the first id had loaded -> new random token (was CoupangPlay.m3zt)
COUPANG_NAME = "Coupang Play streams"
COUPANG_COMPS = ["Premier League"]
COUPANG_IDLE = ("Coupang Play is a South Korean streaming service showing Premier League, Bundesliga, basketball, American football, "
                "motorsport and golf. As this is a streaming service there is no TV Guide for it. Commentary is in English. "
                "Scroll the Coupang Play channels to find the event you want.")


COUPANG_TAIL = (                                  # 23 Nov 2026 (user): closing sentence (like Setanta's) + the Coupang info text under every match block
    "This match is on its own stream - scroll the Coupang Event channels to find it.\n\n" + COUPANG_IDLE,
    "Each match is on its own stream - scroll the Coupang Event channels to find it.\n\n" + COUPANG_IDLE)


def coupang_channel(matches):
    """(id, name, None, shows) for the Coupang Play streams, or None when no matches."""
    kept = [m for m in matches if m["comp"] in COUPANG_COMPS and not m.get("tbc")]
    return streams_channel(kept, COUPANG_ID, COUPANG_NAME, "Coupang Play", "the Coupang Play streams",
                           COUPANG_COMPS, COUPANG_IDLE, comp_in_title=False, tail=COUPANG_TAIL)


# Formula 1 (30 Oct 2026): f1.uk and f1drivers.uk from OpenF1's session list (the SPORT guide already uses it)
# instead of plain placeholder blocks. Each session (Practice 1-3, Sprint Qualifying, Sprint, Qualifying, Race)
# is a block, "🔴 LIVE - F1 Mexico: Race", starting when the coverage starts (race 70 min early, like the
# streams' own "NEXT | MEXICO: RACE | 18:50" names; other sessions 15 min); the time before says what's next.
# The description lists the whole weekend in UK time. No OpenF1 data -> the old plain blocks.
OPENF1_SESSIONS = "https://api.openf1.org/v1/sessions?year={year}"
F1_CHANNELS = [("Formula1.live", "Formula 1", "Formula 1"),      # new id 30 Oct 2026 (user's request)
               ("f1.uk", "Formula 1", "Formula 1"), ("f1drivers.uk", "F1 Drivers", "F1 driver onboards"),
               ("F1Drivers.live", "F1 Drivers", "F1 driver onboards")]   # new id 30 Oct 2026 (PlaylistLabs caches old ids)
# Season schedule first from Jolpica (the Ergast successor - fixed timetable, always available); OpenF1 only as a
# backup, because OpenF1 refuses free requests while a session is live (30 Oct 2026: the run during FP1 got nothing).
JOLPICA_SEASON = "https://api.jolpi.ca/ergast/f1/{year}.json"
JOLPICA_SESSIONS = [("FirstPractice", "Practice 1", 60), ("SecondPractice", "Practice 2", 60),
                    ("ThirdPractice", "Practice 3", 60), ("SprintQualifying", "Sprint Qualifying", 45),
                    ("SprintShootout", "Sprint Qualifying", 45), ("Sprint", "Sprint", 45),
                    ("Qualifying", "Qualifying", 60), ("Race", "Race", 120)]


def jolpica_sessions(years):
    """OpenF1-shaped session dicts from Jolpica's season schedule."""
    out = []
    for year in years:
        try:
            data = get_json(JOLPICA_SEASON.format(year=year))
        except NoData:
            data = None
        races = (((data or {}).get("MRData") or {}).get("RaceTable") or {}).get("Races") or []
        for r in races:
            loc = ((r.get("Circuit") or {}).get("Location") or {})
            gp = str(r.get("raceName") or "").replace(" Grand Prix", "").strip()
            for key, name, mins in JOLPICA_SESSIONS:
                x = r if key == "Race" else r.get(key)
                if not isinstance(x, dict) or not x.get("date") or not x.get("time"):
                    continue
                start = _iso(f"{x['date']}T{x['time']}")
                if not start:
                    continue
                out.append({"session_name": name, "date_start": start.isoformat(),
                            "date_end": (start + timedelta(minutes=mins)).isoformat(),
                            "country_name": "", "location": gp, "meeting_key": f"{year}-{r.get('round')}",
                            "circuit_short_name": str((r.get("Circuit") or {}).get("circuitName") or loc.get("locality") or "")})
    return out
F1_EARLY = {"Race": 70}                 # minutes of build-up before the session; others F1_EARLY_DEFAULT
F1_EARLY_DEFAULT = 15
F1_PLACE_BY_LOCATION = {"United States", "Italy", "Spain"}   # countries with two races: use the city
F1_SHORT = {"Practice 1": "FP1", "Practice 2": "FP2", "Practice 3": "FP3", "Sprint Qualifying": "Sprint Quali",
            "Sprint": "Sprint", "Qualifying": "Quali", "Race": "Race"}


def _iso(text):
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def f1_channels(days):
    """[(id, name, None, shows)] for F1_CHANNELS from OpenF1, or [] when there's no data."""
    now = datetime.now(timezone.utc)
    years = sorted({now.year, (now + timedelta(days=days)).year})
    sess = jolpica_sessions(years)
    src = "Jolpica"
    if not sess:
        src = "OpenF1"
        for year in years:
            try:
                data = get_json(OPENF1_SESSIONS.format(year=year))
            except NoData:
                data = None
            sess += data if isinstance(data, list) else []
    rows = []
    for x in sess:
        start, stop = _iso(x.get("date_start")), _iso(x.get("date_end"))
        name = str(x.get("session_name") or "").strip()
        if not start or not name:
            continue
        stop = stop if stop and stop > start else start + timedelta(hours=2)
        country = str(x.get("country_name") or "").strip()
        place = str(x.get("location") or "").strip()
        gp = place if (country in F1_PLACE_BY_LOCATION or not country) else country
        rows.append({"start": start, "stop": stop, "name": name, "gp": gp or "Grand Prix",
                     "meeting": x.get("meeting_key"), "circuit": str(x.get("circuit_short_name") or "").strip()})
    rows = [r for r in rows if r["stop"] > now - timedelta(hours=6) and r["start"] < now + timedelta(days=days)]
    if not rows:
        print(f"  F1: no {src} sessions in range - plain blocks")
        return []
    rows.sort(key=lambda r: r["start"])
    by_meeting = {}
    for r in rows:
        by_meeting.setdefault(r["meeting"], []).append(r)
    out = []
    for cid, cname, what in F1_CHANNELS:
        shows = []
        for i, r in enumerate(rows):
            weekend = by_meeting.get(r["meeting"], [r])
            plan = ", ".join(f"{F1_SHORT.get(w['name'], w['name'])} {w['start'].astimezone(LONDON):%a %H:%M}"
                             for w in weekend)
            uk = r["start"].astimezone(LONDON)
            word = "Lights out" if r["name"] in ("Race", "Sprint") else "Session starts"
            desc = (f"{what}: {r['gp']} {r['name']}" + (f" ({r['circuit']})" if r["circuit"] else "")
                    + f". {word}: {uk:%a %d %b %H:%M} UK.\n\nThis weekend (UK time): {plan}.")
            early = timedelta(minutes=F1_EARLY.get(r["name"], F1_EARLY_DEFAULT))
            start, stop = r["start"] - early, r["stop"]
            if i + 1 < len(rows):
                nxt = rows[i + 1]["start"] - timedelta(minutes=F1_EARLY.get(rows[i + 1]["name"], F1_EARLY_DEFAULT))
                stop = min(stop, nxt)
            if shows and start < shows[-1]["stop"]:
                start = shows[-1]["stop"]
            if stop <= start:
                continue
            shows.append({
                "comp": "Formula 1", "title": "Formula 1", "sub": "", "desc": desc,
                "start": start, "stop": stop, "when": f"{uk:%a %d %b}, {uk:%H:%M}", "teams": [], "tbc": False,
                "fixed_title": f"F1 - next: {r['gp']} {r['name']}, {uk:%a %H:%M}",
                "fixed_desc": desc, "filler_sub": "", "live_sub": "",
                "live_title": f"🔴 LIVE - F1 {r['gp']}: {r['name']}",
            })
        if shows:        # after the last session of the window: the plain wording, so the channel never goes blank
            shows[-1]["tail"] = (GENERIC_TITLE, "", GENERIC_DESC, "Sports")
        out.append((cid, cname, None, shows))
    print(f"  F1: {len(rows)} sessions from {src}")
    return out


def dummy_channel(chan_id, name, title, desc):
    """A generic channel: back-to-back DUMMY_HOURS blocks, same title and
    description, no secondary title, not tied to any fixtures."""
    now = datetime.now(LONDON)
    t = now.replace(minute=0, second=0, microsecond=0)
    t -= timedelta(hours=t.hour % DUMMY_HOURS)          # align to 00:00, 02:00 ...
    end = t + timedelta(days=DUMMY_DAYS)
    shows = []
    while t < end:
        stop = t + timedelta(hours=DUMMY_HOURS)
        shows.append({
            "comp": "Sports", "title": title, "sub": "", "desc": desc,
            "start": t.astimezone(timezone.utc), "stop": stop.astimezone(timezone.utc),
            "when": "", "teams": [], "tbc": False, "live_sub": "", "not_live": True,
        })
        t = stop
    return (chan_id, name, None, shows)


# 22 Nov 2026 (user): until the quarter-finals appear in the guide, the eight clubs still in the Carabao Cup say what is next (same ids).
# Delete this block (CARABAO_NEXT_*) once the ties are listed. The other Carabao channels keep the plain "no match listed" text.
CARABAO_THROUGH = {"Everton.Carabao", "Fleetwood.Town.Carabao", "Manchester.City.Carabao", "Bradford.City.Carabao",
                   "Crystal.Palace.Carabao", "Sunderland.Carabao", "Liverpool.Carabao", "Bournemouth.Carabao"}
CARABAO_NEXT_TITLE = "Next Round: Quarter Finals"
CARABAO_NEXT_SUB = "Week commencing Monday 14th December"
CARABAO_NEXT_DESC = ("{club}: Next Round: Quarter Finals. To be played week commencing Monday 14th December. "
                     "The match is added here as soon as it appears in the guide.")


# 22 Nov 2026 (user): FA Cup and UEFA clubs say what is next too, until the match is listed. Delete the entries once they are no longer needed.
# FA Cup (22 Nov 2026, user): the filler starts at the THIRD round, not the second (second-round ties appear in the guide by themselves).
# After the second round (4-7 Dec) the winners are read from ESPN by facup_r2_winners(); FACUP_R3_CLUBS can add any by hand (names as the guide has them, without " FA Cup").
FACUP_R3_CLUBS = set()
FACUP_R2_LAST_DAY = date(2026, 12, 7)          # last day of the second-round ties (Fri 4 - Mon 7 Dec)
FACUP_R3_SUB = "Weekend of Friday 8th January 2027"
UEFA_MATCHDAYS = {}        # 22 Nov 2026 (user): the real next match is shown instead (next_match_text); entries here would add a "Next: Matchday N" fallback


# 22 Nov 2026 (user): a cup / UEFA club channel with no match in the window shows its NEXT match when ESPN already lists one (a longer look-ahead,
# for these idle channels only - the normal blocks and the 10-day window are unchanged).
NEXT_COMPS = ["FA Cup", "Carabao Cup", "UEFA Champions League", "UEFA Europa League", "UEFA Conference League"]
NEXT_LOOKAHEAD_DAYS = 60
NEXT_MATCHES = {}          # (competition, club name) -> {"ko": London datetime, "home", "away", "tbc"}


def _nm_key(name):
    import html as _h
    return _club_key(_h.unescape(name or ""))


def fetch_next_matches(first_day):
    """Fill NEXT_MATCHES with each club's earliest listed match from first_day on (ESPN, one request per day and competition)."""
    NEXT_MATCHES.clear()
    days = [first_day + timedelta(days=i) for i in range(NEXT_LOOKAHEAD_DAYS)]
    for comp in NEXT_COMPS:
        slug = COMPETITIONS[comp][0]

        def grab(day):
            try:
                return ((get_json(f"{ESPN_BASE}/{slug}/scoreboard", {"dates": f"{day:%Y%m%d}"}) or {}).get("events")) or []
            except Exception:
                return []
        n = 0
        with ThreadPoolExecutor(max_workers=8) as pool:
            for evs in pool.map(grab, days):
                for ev in evs:
                    status = ((ev.get("status") or {}).get("type") or {}).get("name", "")
                    if status in SKIP_STATUSES or not ev.get("date"):
                        continue
                    cmp_ = (ev.get("competitions") or [{}])[0]
                    sides = {c.get("homeAway"): c for c in cmp_.get("competitors", [])}
                    if "home" not in sides or "away" not in sides:
                        continue
                    h, a = sides["home"].get("team") or {}, sides["away"].get("team") or {}
                    hn, an = short_name(h.get("displayName")), short_name(a.get("displayName"))
                    if not (hn and an):
                        continue
                    ko = parse_espn_time(ev["date"]).astimezone(LONDON)
                    rec = {"ko": ko, "home": hn, "away": an, "tbc": cmp_.get("timeValid") is False,
                           "ids": {_nm_key(hn): str(h.get("id", "")), _nm_key(an): str(a.get("id", ""))}}
                    n += 1
                    for who in (hn, an):
                        k = (comp, _nm_key(who))
                        if k not in NEXT_MATCHES or ko < NEXT_MATCHES[k]["ko"]:
                            NEXT_MATCHES[k] = rec
        print(f"  Next-match look-ahead, {comp}: {n} fixtures")


def next_match_text(club, comp):
    """(title, sub, desc) for the club's next listed match, or None."""
    r = NEXT_MATCHES.get((comp, _nm_key(club)))
    if not r:
        return None
    ko = r["ko"]
    when = f"{ko:%a %d %b}" + (", time to be confirmed" if r["tbc"] else f", {ko:%H:%M}")
    tie = f"{r['home']} v {r['away']}"
    return (f"Next match: {tie}", when,
            f"{club}: {comp}, {tie}, {when}. The full match listing appears on this channel nearer the time.")


_FACUP_R2 = {"winners": None}


def facup_r2_winners():
    """Names of the clubs that won an FA Cup second-round tie (4-7 Dec 2026), read from ESPN's finished results; empty when they can't be read.
    No replays: a tie is always settled on the day (penalties / extra time), ESPN marks the winner."""
    if _FACUP_R2["winners"] is None:
        won = set()
        try:
            for d in range(4, 8):
                data = get_json(f"{ESPN_BASE}/eng.fa/scoreboard", {"dates": f"202612{d:02d}"}) or {}
                for ev in data.get("events") or []:
                    if not (((ev.get("status") or {}).get("type") or {}).get("completed")):
                        continue
                    for c in (ev.get("competitions") or [{}])[0].get("competitors", []):
                        if c.get("winner") and (c.get("team") or {}).get("displayName"):
                            won.add(_club_key(short_name(c["team"]["displayName"])))
        except Exception as e:                      # NoData or a network problem: leave the plain text
            print(f"  NOTE: FA Cup second-round results not read ({e})")
        _FACUP_R2["winners"] = won
        print(f"  FA Cup second round: {len(won)} winning clubs read from ESPN")
    return _FACUP_R2["winners"]


def _club_key(n):
    return n.replace("Utd", "United").replace("MK Dons", "Milton Keynes Dons").replace("&amp;", "&").strip()


def next_up(e, club, comp):
    """(title, sub, desc) for a club channel with no match listed yet but a known next round / matchday, else None."""
    today = datetime.now(LONDON).date()
    if comp == "Carabao Cup" and e["id"] in CARABAO_THROUGH:
        return CARABAO_NEXT_TITLE, CARABAO_NEXT_SUB, CARABAO_NEXT_DESC.format(club=club)
    if comp == "FA Cup":
        through = {_club_key(c) for c in FACUP_R3_CLUBS}
        if FACUP_R2_LAST_DAY < today < date(2027, 1, 9):
            through |= facup_r2_winners()
        if _club_key(club) in through and today < date(2027, 1, 9):
            return ("Next Round: Third Round", FACUP_R3_SUB,
                    f"{club}: Next Round: Third Round. Ties will be played on the weekend of Friday 8th January 2027. "
                    f"The match is added here as soon as it appears in the guide.")
        return None
    for label, last, dates in UEFA_MATCHDAYS.get(comp, []):
        if today <= last:
            return (f"Next: {label}", dates,
                    f"{club}: Next up is {label}, to be played {dates}. The match is added here as soon as it appears in the guide.")
    return None


def known_tie_entries(english, bases):
    """22 Nov 2026 (user: the FA Cup second-round ties are already known, so every club with one should have its channel now): entries like those in
    CUP_CHANNELS_FILE for each English-league club that has a FA Cup / Carabao Cup match in the look-ahead (NEXT_MATCHES) but no channel yet."""
    out = []
    for (comp, key), rec in NEXT_MATCHES.items():
        if comp not in ("FA Cup", "Carabao Cup"):
            continue
        tid = (rec.get("ids") or {}).get(key, "")
        if tid and tid in english and tid in bases:
            out.append({"id": f"{bases[tid]}.{COMPETITIONS[comp][1]}", "name": f"{english[tid]} {comp}", "comp": comp})
    return out


def cup_idle_channels(have, suffix, extra=(), logo_by_name=None):
    """Channels listed in CUP_CHANNELS_FILE (plus `extra` known-tie entries) that have no match in the window (not in `have`): TAIL_HOURS blocks saying so."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), CUP_CHANNELS_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            entries = json.load(f).get("channels", [])
    except (OSError, ValueError) as e:
        print(f"  NOTE: {CUP_CHANNELS_FILE} not read ({e}) - only cup channels with a known tie are added")
        entries = []
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    end = now + timedelta(days=CUP_IDLE_DAYS)
    out = []
    have = set(have)
    n_listed = len(entries)
    entries = list(entries) + list(extra)
    for e in entries:
        sbase, sext = e["id"].rsplit(".", 1)
        cid, name, comp = club_id(sbase, sext, suffix), e["name"], e["comp"]
        if cid in have:
            continue
        have.add(cid)
        club = name[:-len(comp)].strip() if name.endswith(comp) else name
        fmt = {"club": club, "comp": comp, "days": FIXTURE_WINDOW_DAYS}
        shows, t = [], now
        nxt = next_match_text(club, comp) or next_up(e, club, comp)
        while t < end:
            b = min(t + timedelta(hours=TAIL_HOURS), end)
            ttl, sub, dsc = nxt or (NO_MATCH_TITLE.format(**fmt), NO_MATCH_SUB, CUP_IDLE_DESC.format(**fmt))
            shows.append({"comp": comp, "title": ttl, "sub": sub, "desc": dsc, "start": t, "stop": b, "when": "", "teams": [],
                          "tbc": False, "live_sub": sub, "not_live": True})
            t = b
        out.append((cid, name, (logo_by_name or {}).get(club), shows))   # 22 Nov 2026: with the club badge - every channel PlaylistLabs lists has an <icon>, these had none
    print(f"  Cup channels without a match in the window: {len(out)} ({n_listed} listed in {CUP_CHANNELS_FILE}, {len(extra)} from known ties)")
    return out


def no_match_channel(chan_id, name, logo, club, comp):
    """A club's own-league channel when it has no match in the window: back-to-back NO_MATCH_HOURS blocks saying so."""
    now = datetime.now(LONDON)
    t = now.replace(minute=0, second=0, microsecond=0)
    t -= timedelta(hours=t.hour % NO_MATCH_HOURS)
    end = t + timedelta(days=DUMMY_DAYS)
    fmt = {"club": club, "comp": comp, "days": FIXTURE_WINDOW_DAYS}
    desc = (NATIONS_NO_MATCH_DESC if comp == NATIONS_COMP else NO_MATCH_DESC).format(**fmt)   # national teams: no "cup weekend / international break" text
    shows = []
    while t < end:
        stop = t + timedelta(hours=NO_MATCH_HOURS)
        shows.append({
            "comp": comp, "title": NO_MATCH_TITLE.format(**fmt), "sub": NO_MATCH_SUB,
            "desc": desc,
            "start": t.astimezone(timezone.utc), "stop": stop.astimezone(timezone.utc),
            "when": "", "teams": [], "tbc": False, "live_sub": NO_MATCH_SUB, "not_live": True,
        })
        t = stop
    return (chan_id, name, logo, shows)


def goal_rush_channel(matches, suffix, now=None):
    """A 'Premier League Goal Rush' channel: one programme for every time slot in
    which at least GOAL_RUSH_MIN Premier League matches kick off together
    (usually Saturday 15:00), listing the matches in that slot."""
    on_air = ""
    if GOAL_RUSH_ON:
        names = GOAL_RUSH_ON[0] if len(GOAL_RUSH_ON) == 1 else \
            ", ".join(GOAL_RUSH_ON[:-1]) + " and " + GOAL_RUSH_ON[-1]
        on_air = f" On {names}."
    slots = {}
    for m in matches:
        if m["comp"] == GOAL_RUSH_COMP and not m.get("tbc"):
            slots.setdefault(m["start"], []).append(m)
    listings = load_main_game_listings() if GOAL_RUSH_MAIN_FROM else []
    today_uk = (now or datetime.now(timezone.utc)).astimezone(LONDON).date()
    shows = []
    for start, ms in sorted(slots.items()):
        if len(ms) < GOAL_RUSH_MIN:
            continue
        ko = start.astimezone(LONDON)
        live_start = start - timedelta(minutes=GOAL_RUSH_EARLY_MINUTES)   # show starts before kick-off
        reveal = datetime(ko.year, ko.month, ko.day, GOAL_RUSH_REVEAL_HOUR,
                          tzinfo=LONDON).astimezone(timezone.utc)
        reveal = min(reveal, live_start)
        games = ", ".join(sorted(m["title"] for m in ms))
        generic = f"Goal Rush. Live action from {len(ms)} matches: {games}.{on_air}"
        mw = league_matchweek(GOAL_RUSH_COMP, ko.date())      # 16 Nov 2026 (user): Goal Rush shows the match week too
        mw_comp = f"{GOAL_RUSH_COMP} (MW{mw})" if mw else GOAL_RUSH_COMP   # "Premier League (MW11)"
        mw_tag = f" (MW{mw})" if mw else ""                              # " (MW11)"
        show = {
            "comp": GOAL_RUSH_COMP, "title": "Goal Rush", "sub": mw_comp,
            "desc": generic, "generic_desc": generic, "reveal": reveal,
            "start": live_start,
            "stop": max(m["stop"] for m in ms),
            "when": f"{ko:%a %d %b}, {ko:%H:%M}", "teams": [], "tbc": False,
            "filler_head": f"Up Next: Goal Rush, {ko:%A}.",   # description starts "Next Up: Goal Rush, Saturday. Live action from ..."
            "filler_sub": f"Up Next: Goal Rush {ko:%a} {ko.day} {ko:%b}{mw_tag}",
            "live_sub": mw_comp,                         # secondary title: Premier League (MW11)
            "live_title": "🔴 LIVE: Goal Rush",         # title of the show itself
        }
        main = find_main_game(ms, listings) if listings else None
        if today_uk < ko.date() and not main:
            # not matchday yet and no source channel lists the main game: generic "Coming up" blocks up to the
            # reveal time, then nothing - so PlaylistLabs can still add the main-game blocks on matchday.
            # 15 Nov 2026 (user: "Goal Rush doesn't announce the match", it is always the one on Hub Premier 1 / Sky Sport NZ 8):
            # as soon as a GOAL_RUSH_MAIN_FROM channel lists the match, it is named at once (see below), any day before
            print(f"  Goal Rush {ko:%a %d %b %H:%M}: before matchday - generic blocks until "
                  f"{reveal.astimezone(LONDON):%a %H:%M}, main game named on the day")
            show.update({"start": reveal, "stop": reveal, "filler_only": True})
            shows.append(show)
            break                       # later slots wait too, so nothing is skipped
        if main:
            others = sorted(m["title"] for m in ms if m is not main)
            print(f"  Goal Rush {ko:%a %d %b %H:%M}: main game {main['title']}"
                  + (" (named early: a source channel already lists it)" if today_uk < ko.date() else ""))
            show["desc"] = (f"Goal Rush. Main game: {main['title']}, with updates and "
                            f"goal flashes from {', '.join(others)}.{on_air}")
            show["generic_desc"] = show["desc"]          # the \"Next Up\" blocks before the show name it too
            show["filler_sub"] = f"Main game: {main['title']}{mw_tag}"   # 15 Nov 2026 (user): the "Next Up" blocks' second title was "Next Up: Goal Rush Sat 21 Nov"; the LIVE block keeps "Premier League"
            show["live_sub"] = f"Main game: {main['title']}{mw_tag}"   # 16 Nov 2026 (user): the LIVE block's second title was "Premier League (MW11)"; with no main game named it stays that
        else:
            print(f"  Goal Rush {ko:%a %d %b %H:%M}: main game not listed - generic description")
        shows.append(show)
    if not shows:               # no Premier League matchday in the window: plain blocks, never an empty channel
        return dummy_channel(f"{GOAL_RUSH_ID}{suffix}", "Goal Rush", GOAL_RUSH_IDLE_TITLE,
                             GOAL_RUSH_IDLE_DESC)
    if not shows[-1].get("filler_only"):      # (a pre-matchday filler stays open for the main-game blocks)
        shows[-1]["tail"] = (GOAL_RUSH_IDLE_TITLE, "", GOAL_RUSH_IDLE_DESC, "Sports")
    return (f"{GOAL_RUSH_ID}{suffix}", "Goal Rush", None, shows)


# TNT Sports 3 Champions League Goals show (19 Nov 2026, user: "on Champions League nights TNT Sports 3 is not a dedicated match channel,
# it is a Goals show very similar to Goal Rush ... create a guide specifically for TNT Sports 3 on Champions League nights").
# One block per Champions League night, at the times TNT Sports 3 airs its "UCL Goals Show" (read from the SPORT guide), listing that
# night's fixtures; "Next Up" blocks before it and the plain text after it, like Goal Rush. A new id, so PlaylistLabs loads fresh text.
TNT3_GOALS_CHANNEL = True
TNT3_GOALS_ID = "UK.TNTSports3UCL.x8vn"       # x8vn = the UEFA club-competitions token (see the new-id convention)
TNT3_GOALS_NAME = "TNT Sports 3 Champions League"
GOLAZO_GOALS_ID = "US.CBSSportsGolazoUCL.x8vn"      # 19 Nov 2026 (user): the same for CBS Sports Golazo
GOLAZO_GOALS_NAME = "CBS Sports Golazo Champions League"
GOLAZO_SHOW = "The Golazo Show"       # 19 Nov 2026 (user): the show's name; CBS, and the regulars (Kate Abdo with Thierry Henry, Micah Richards, Jamie Carragher)
GOLAZO_EXTRA = " Kate Abdo hosts on CBS Sports Golazo Network, with Thierry Henry, Micah Richards and Jamie Carragher."
GOLAZO_IDLE_DESC = ("The Golazo Show. On Champions League match nights CBS Sports Golazo Network carries The Golazo Show: live goals from every "
                    "match, hosted by Kate Abdo with Thierry Henry, Micah Richards and Jamie Carragher. On other nights it shows the regular CBS Sports Golazo Network schedule.")
TNT3_GOALS_SOURCE = "UK.TNTSports3"           # SPORT guide channel whose Goals show gives the times
TNT3_GOALS_COMP = "UEFA Champions League"
TNT3_GOALS_IDLE_TITLE = "UCL Goals Show"
TNT3_GOALS_IDLE_DESC = ("UCL Goals Show. On Champions League match nights TNT Sports 3 carries a live goals show with the goals "
                        "from every match as they happen. It is not a dedicated match channel. On other nights it shows other TNT Sports programmes.")


# 19 Nov 2026 (user): in the league phase (Matchday 1-8) there are too many matches a night to name them all, so the Goals show text names
# the English and Scottish teams' matches and the bigger, more popular clubs, then "Amongst other matches" - and once the league phase is over it
# names every match that night.
UCL_FEATURED_BIG = ["real madrid", "barcelona", "bayern", "paris saint", "psg", "juventus", "inter", "milan", "atletico", "dortmund",
                    "napoli", "benfica", "porto", "sporting", "ajax"]
UCL_FEATURED_SCOTTISH = ["celtic", "rangers", "aberdeen", "hearts", "heart of midlothian", "hibernian", "dundee", "motherwell",
                         "kilmarnock", "st mirren", "livingston", "falkirk", "st johnstone", "ross county", "partick"]


def _plain(text):
    return unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()


def ucl_featured(m, english_ids):
    """True for a match with an English or Scottish team, or one of the bigger clubs (UCL_FEATURED_BIG)."""
    for t in m.get("teams") or []:
        if str(t.get("id", "")) in english_ids:
            return True
        name = _plain(t.get("displayName"))
        if any(k in name for k in UCL_FEATURED_SCOTTISH + UCL_FEATURED_BIG):
            return True
    return False


def tnt3_goals_channel(matches, suffix, now=None, chan_id=None, chan_name=None, show="UCL Goals Show", idle_desc=None, extra="", english_ids=()):
    """'UCL Goals Show' channel: one programme per TNT Sports 3 Champions League Goals show, naming that night's fixtures.
    19 Nov 2026 (user): CBS Sports Golazo is a copy ("covers exactly the same matches in a similar way") - same times and text, own id."""
    now = now or datetime.now(timezone.utc)
    cid = f"{chan_id or TNT3_GOALS_ID}{suffix}"
    chan_name = chan_name or TNT3_GOALS_NAME
    idle_desc = idle_desc or TNT3_GOALS_IDLE_DESC
    shows = []
    for _, start, stop, text in load_guide_listings([TNT3_GOALS_SOURCE]):
        low = text.lower()
        if "goals show" not in low or "champions league" not in low or stop <= now:
            continue
        start, stop = start.astimezone(timezone.utc), stop.astimezone(timezone.utc)
        ko = start.astimezone(LONDON)
        night_ms = [m for m in matches
                    if m["comp"] == TNT3_GOALS_COMP and not m.get("tbc") and m["start"].astimezone(LONDON).date() == ko.date()
                    and m["start"] >= start]         # 19 Nov 2026 (user): the early (5:45pm) games are over before the show starts - not mentioned
        league_phase = (cup_round(TNT3_GOALS_COMP, ko.date()) or "").startswith("Matchday")
        shown = [m for m in night_ms if ucl_featured(m, english_ids)] if league_phase else night_ms
        games = sorted(m["title"].replace("M\u00fcnchen", "Munich") for m in shown)   # always "Bayern Munich", never "Bayern M\u00fcnchen" (user)
        # 19 Nov 2026 (user): "Action from A v B, C v D ... and all other ties played tonight."
        if games and len(shown) < len(night_ms):
            desc = f"{show}. Action from {', '.join(games)} and all other ties played tonight.{extra}"
        elif games:
            desc = f"{show}. Action from {', '.join(games[:-1])} and {games[-1]}.{extra}" if len(games) > 1 else f"{show}. Action from {games[0]}.{extra}"
        else:
            desc = f"{show}. Action from all the Champions League ties played tonight.{extra}"
        shows.append({
            "comp": TNT3_GOALS_COMP, "title": show, "sub": "", "desc": desc,
            "start": start, "stop": stop, "when": f"{ko:%a %d %b}, {ko:%H:%M}", "teams": [], "tbc": False,
            "fixed_title": f"{show} - {ko:%A}", "fixed_desc": desc,
            "filler_sub": f"Up Next: {show} {ko:%A}",
            "live_title": f"\U0001F534 LIVE: {show}", "live_sub": TNT3_GOALS_COMP,
        })
    shows.sort(key=lambda m: m["start"])
    if not shows:
        return dummy_channel(cid, chan_name, show, idle_desc)
    shows[-1]["tail"] = (show, "", idle_desc, "Sports")
    return (cid, chan_name, None, shows)



def build_channels(matches, english, suffix, english_only):
    """[(channel_id, display_name, logo, [matches])], sorted by name."""
    names, logos = dict(english), {}
    if NO_MATCH_CHANNELS and not english_only:
        for tid, nm in OTHER_CLUBS.items():
            names.setdefault(tid, nm)
    for m in matches:
        for t in m["teams"]:
            tid = str(t.get("id", ""))
            if tid:
                names.setdefault(tid, short_name(t.get("displayName")) or f"Team {tid}")
                logos.setdefault(tid, t.get("logo"))

    # Unique id base per club (Brentford, Real.Madrid, ...)
    bases, used = {}, set()
    for tid, name in sorted(names.items(), key=lambda kv: kv[1] or ""):
        base = slugify(name or "") or f"team{tid}"
        if base in used:
            base = f"{base}.{tid}"
        used.add(base)
        bases[tid] = base

    grouped = {}
    for m in matches:
        for t in m["teams"]:
            tid = str(t.get("id", ""))
            if not tid:
                continue
            if tid in english or (not english_only and m["comp"] in UEFA_COMPETITIONS + OTHER_LEAGUES):
                grouped.setdefault((tid, m["comp"]), []).append(m)

    channels = []
    for (tid, comp), ms in grouped.items():
        ext = COMPETITIONS[comp][1]
        channels.append((club_id(bases[tid], ext, suffix), f"{names[tid]} {comp}",
                         logos.get(tid), sorted(ms, key=lambda m: m["start"])))
    if NO_MATCH_CHANNELS:
        for tid, comp in CLUB_LEAGUE.items():
            if (tid, comp) in grouped or tid not in names or (english_only and tid not in english):
                continue
            channels.append(no_match_channel(club_id(bases[tid], COMPETITIONS[comp][1], suffix),
                                             f"{names[tid]} {comp}", logos.get(tid), names[tid], comp))
    if UEFA_CHANNEL and not english_only:
        channels.append(uefa_channel(matches, suffix))
    for cid, cname, ctitle, cdesc in DUMMY_CHANNELS:
        channels.append(dummy_channel(f"{cid}{suffix}", cname, ctitle, cdesc))
    f1 = f1_channels(F1_LOOKAHEAD_DAYS)
    for cid, cname, logo, shows in f1:
        channels.append((f"{cid}{suffix}", cname, logo, shows))
    if not f1:                                         # OpenF1 down: the old placeholder blocks, same ids
        for fid in ("Formula1.live", "f1.uk"):
            channels.append(dummy_channel(f"{fid}{suffix}", "Formula 1", GENERIC_TITLE, GENERIC_DESC))
        for fid in ("F1Drivers.live", "f1drivers.uk"):
            channels.append(dummy_channel(f"{fid}{suffix}", "F1 Drivers", GENERIC_TITLE, GENERIC_DESC))
    if SKYPLUS_CHANNEL:
        sp = skyplus_channel(matches)
        if sp:
            channels.append((f"{sp[0]}{suffix}",) + sp[1:])
        else:                                          # no EFL in range: plain blocks, same id
            channels.append(dummy_channel(f"{SKYPLUS_ID}{suffix}", SKYPLUS_NAME,
                                          "Live at event time only.", SKYPLUS_IDLE))
    if SETANTA_CHANNEL:
        st = setanta_channel(matches)
        if st:
            channels.append((f"{st[0]}{suffix}",) + st[1:])
        else:                                          # no matches in range: plain blocks, same id
            channels.append(dummy_channel(f"{SETANTA_ID}{suffix}", SETANTA_NAME,
                                          "Live at event time only.", SETANTA_IDLE))
    for o in ONE_OFFS:
        oc = one_off_channel(o)
        if oc[3][-1]["stop"] > datetime.now(timezone.utc) - timedelta(hours=1):          # gone an hour after the match
            channels.append((f"{oc[0]}{suffix}",) + oc[1:])
    if PLPLUS_CHANNEL:
        pl = plplus_channel(matches)
        if pl:
            channels.append((f"{pl[0]}{suffix}",) + pl[1:])
        else:                                          # no matches in range: plain blocks, same id
            channels.append(dummy_channel(f"{PLPLUS_ID}{suffix}", PLPLUS_NAME,
                                          "Live at event time only.", PLPLUS_IDLE))
    if MONOMAX_CHANNEL:
        mm = monomax_channel(matches)
        if mm:
            channels.append((f"{mm[0]}{suffix}",) + mm[1:])
        else:                                          # no matches in range: plain blocks, same id
            channels.append(dummy_channel(f"{MONOMAX_ID}{suffix}", MONOMAX_NAME,
                                          "Live at event time only.", MONOMAX_IDLE))
    if PLLIVE_CHANNEL:
        pll = pllive_channel(matches)
        if pll:
            channels.append((f"{pll[0]}{suffix}",) + pll[1:])
        else:                                          # no matches in range: plain blocks, same id
            channels.append(dummy_channel(f"{PLLIVE_ID}{suffix}", PLLIVE_NAME,
                                          "Live at event time only.", PLLIVE_IDLE))
    if PPV_CHANNEL:
        channels.append(dummy_channel(f"{PPV_ID}{suffix}", PPV_NAME, PPV_TITLE, PPV_DESC))
    if COUPANG_CHANNEL:
        cp = coupang_channel(matches) if COUPANG_LIST_MATCHES else None
        if cp:
            channels.append((f"{cp[0]}{suffix}",) + cp[1:])
        else:                                          # no matches in range: plain blocks, same id
            channels.append(dummy_channel(f"{COUPANG_ID}{suffix}", COUPANG_NAME,
                                          "Live at event time only.", COUPANG_IDLE))
    if GOAL_RUSH:
        gr = goal_rush_channel(matches, suffix)
        if gr:
            channels.append(gr)
    if TNT3_GOALS_CHANNEL and not english_only:
        channels.append(tnt3_goals_channel(matches, suffix, english_ids=set(english)))
        channels.append(tnt3_goals_channel(matches, suffix, chan_id=GOLAZO_GOALS_ID, chan_name=GOLAZO_GOALS_NAME,
                                        show=GOLAZO_SHOW, idle_desc=GOLAZO_IDLE_DESC, extra=GOLAZO_EXTRA,
                                        english_ids=set(english)))
    logo_by_name = {}
    for tid, nm in names.items():
        if nm and str(tid).isdigit():
            logo_by_name.setdefault(nm, logos.get(tid) or f"https://a.espncdn.com/i/teamlogos/soccer/500/{tid}.png")
    channels.extend(cup_idle_channels({c[0] for c in channels}, suffix, known_tie_entries(english, bases), logo_by_name))
    channels.sort(key=lambda c: c[1])
    return channels


# --------------------------------------------------------------------------
# XMLTV
# --------------------------------------------------------------------------
# 12-hour clock (lower case, no space, minutes dropped on the hour: 12:30am, 3pm, 5:45pm) in every title, secondary title and description (6 Nov 2026, user request: "across the board"; the same
# code is in SPORT_epg.py, football_epg.py, scottish_epg.py, event_epg.py, USA_epg.py, TEAMS_epg.py and GENERAL_epg.py). Applied LAST,
# where each programme is written, so nothing that parses the 24-hour text earlier is affected. Every time these scripts put into
# text is UK time (Europe/London) already - see the audit in the handover.
def _clock_part(h, m):
    """12-hour clock, lower case, no space, minutes dropped on the hour: 12:30am, 3pm, 5:45pm"""
    if not m and h in (0, 12):                    # 14 Nov 2026 (user): exactly 12am / 12pm are just the word - "Midnight", "Midday" (13 Nov had "12am Midnight" / "12pm Midday")
        return "Midnight" if h == 0 else "Midday"
    return f"{(h % 12) or 12}{(':%02d' % m) if m else ''}{'am' if h < 12 else 'pm'}"


CLOCK_24H = re.compile(r"(?<![\d:.])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])(?!\s?[AaPp]\.?[Mm])(?!\.\d)")
CLOCK_SHORT = re.compile(r"(?<![\w:.])(\d{1,2})(?:[:.]([0-5]\d))?\s?([AaPp])(?:\.[Mm]\.|[Mm])(?!\w)(?! (?:Midnight|Midday)\b)")


def clock12(text):
    """EVERY clock time in a title / secondary title / description -> 12-hour with AM / PM (6 Nov 2026, user request, whole Sport
    guide; applied last, in add_programme, so nothing that parses the 24-hour text is affected): "19:00" -> "7pm", "00:15" ->
    "12:15am", "9:00 PM" / "3.30pm" style -> "9pm" / "3:30pm". Skipped: lap times ("1:23.456"), h:mm:ss, anything already "7:45 PM"."""
    t = CLOCK_24H.sub(lambda m: _clock_part(int(m.group(1)), int(m.group(2))), text or "")

    def short(m):
        h = int(m.group(1))
        if not 1 <= h <= 12:
            return m.group(0)
        mm = m.group(2)
        if h == 12 and (not mm or mm == '00'):    # 14 Nov 2026 (user): "12am" / "12pm" on the hour -> just "Midnight" / "Midday"
            return "Midnight" if m.group(3).lower() == 'a' else "Midday"
        return f"{h}{(':' + mm) if mm and mm != '00' else ''}{'am' if m.group(3).lower() == 'a' else 'pm'}"
    return CLOCK_SHORT.sub(short, t)


def add_programme(tv, chan_id, start, stop, title, sub, desc, comp, live=False):
    title, sub, desc = clock12(title), clock12(sub), clock12(desc)   # 12-hour clock (6 Nov 2026)
    p = ET.SubElement(tv, "programme", {
        "start": xmltv_time(start), "stop": xmltv_time(stop), "channel": chan_id})
    ET.SubElement(p, "title", {"lang": "en"}).text = title
    if sub:                                   # "" = no secondary title (UEFA.comps)
        ET.SubElement(p, "sub-title", {"lang": "en"}).text = sub
    ET.SubElement(p, "desc", {"lang": "en"}).text = desc
    cats = ("Sports",) if comp == "Sports" else ("Sports", "Football", comp)   # generic: Sports only
    for cat in cats + (("Live",) if live else ()):
        ET.SubElement(p, "category", {"lang": "en"}).text = cat


def countdown(delta):
    """timedelta -> '2d 6h', '5h', '45m'."""
    mins = max(int(delta.total_seconds() // 60), 0)
    d, rem = divmod(mins, 24 * 60)
    h, m = divmod(rem, 60)
    if d:
        return f"{d}d {h}h" if h else f"{d}d"
    if h:
        return f"{h}h {m}m" if m else f"{h}h"
    return f"{m}m"


def filler_blocks(start, stop):
    """[start, stop) as one piece, or split on FILLER_HOURS clock boundaries."""
    if not FILLER_HOURS:
        if start < stop:
            yield start, stop
        return
    cur = start
    while cur < stop:
        local = cur.astimezone(LONDON).replace(minute=0, second=0, microsecond=0)
        boundary = local + timedelta(hours=FILLER_HOURS - local.hour % FILLER_HOURS)
        nxt = min(boundary.astimezone(timezone.utc), stop)
        if nxt <= cur:                      # safety net around clock changes
            nxt = min(cur + timedelta(hours=1), stop)
        yield cur, nxt
        cur = nxt


def build_xmltv(channels, filler):
    tv = ET.Element("tv", {"generator-info-name": "football_epg.py",
                           "source-info-name": "ESPN"})
    for chan_id, name, logo, _ in channels:
        c = ET.SubElement(tv, "channel", {"id": chan_id})
        ET.SubElement(c, "display-name", {"lang": "en"}).text = name
        if logo:
            ET.SubElement(c, "icon", {"src": logo})

    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    count = 0
    for chan_id, cname, _, ms in channels:
        last_stop = None
        for m in ms:
            start, stop = m["start"], m["stop"]
            if m.get("teams"):                         # club matches go LIVE a little before kick-off
                start -= timedelta(minutes=MATCH_EARLY_MINUTES)
            if last_stop and start < last_stop:       # overlapping fixtures
                start = last_stop
                if stop <= start:
                    continue
            if filler:
                cuts = [last_stop or now]
                rv = m.get("reveal")             # Goal Rush: generic text before the reveal time
                if rv and cuts[0] < rv < start:
                    cuts.append(rv)
                cuts.append(start)
                pieces = [blk for i in range(len(cuts) - 1)
                          for blk in filler_blocks(cuts[i], cuts[i + 1])]
                for idx, (a, b) in enumerate(pieces):
                    # 8 Nov 2026 (user): every block before the match says "Next Match" - only the LAST block, right before the red-ball
                    # LIVE block, says "Next Up" (Goal Rush and the fixed UEFA texts keep their own wording)
                    lab = "Up Next" if idx == len(pieces) - 1 else "Next Match"
                    d = m["generic_desc"] if rv and a < rv else m["desc"]
                    if FILLER_STYLE == "next":
                        f_title = f"Next: {m['title']} - {m['when']}"
                        f_desc = f"Coming up: {d}"
                    else:
                        f_title = f"{m['title']} ({m['when']})"
                        if "filler_head" in m:       # Goal Rush: "Next Up: Goal Rush, Saturday. Live action ..."
                            f_desc = m["filler_head"] + (d[len("Goal Rush."):] if d.startswith("Goal Rush.") else " " + d)
                        else:
                            f_desc = d              # 17 Nov (user): no "Next Match:" / "Next Up:" in the description (title and secondary title keep it)
                    if "fixed_title" in m:        # UEFA.id: same title/description throughout
                        f_title, f_desc = m["fixed_title"], m["fixed_desc"]
                    if COUNTDOWN:    # optional "- kick-off in 2d 23h" per block
                        f_title += f" - kick-off in {countdown(start - a)}"
                    f_sub = m.get("filler_sub")
                    if f_sub is None:
                        f_sub = f"{lab}: {m['sub']}"
                        if FILLER_STYLE != "next" and "fixed_title" not in m:
                            # 20 Nov 2026 (user): "Next Match:" / "Next Up:" in the TITLE, before the team names; the secondary title is just the competition
                            f_title, f_sub = f"{lab}: {f_title}", m["sub"]
                    add_programme(tv, chan_id, a, b, f_title, f_sub, f_desc, m["comp"])
                    count += 1
            if m.get("filler_only"):                  # Goal Rush before matchday: no show yet
                last_stop = start
                continue
            # the match itself: title "🔴 LIVE: A v B", secondary title "Premier League"
            live_title = m.get("live_title") or (f"🔴 LIVE: {m['title']}" if m.get("teams")
                                                 else m.get("fixed_title", m["title"]))
            add_programme(tv, chan_id, start, stop, live_title,
                          m.get("live_sub", m["sub"]), m.get("live_desc") or m.get("fixed_desc", live_desc(m)),   # 🔴 is in the title
                          m["comp"], live=not m.get("not_live"))
            count += 1
            last_stop = stop
        ended_to = last_stop
        if (filler and ENDED_FILLER and ms and last_stop and ms[-1].get("teams") and not ms[-1].get("filler_only")
                and last_stop <= now + timedelta(hours=ENDED_LOOKAHEAD_HOURS)
                and last_stop + timedelta(hours=ENDED_HOURS) > now):
            m = ms[-1]       # the channel's last match: say it has ended instead of going blank
            ended_to = last_stop + timedelta(hours=ENDED_HOURS)
            for a, b in filler_blocks(max(last_stop, now), ended_to):
                add_programme(tv, chan_id, a, b, f"{m['title']} ({m.get('when', '')})".replace(" ()", ""),
                              ENDED_TEXT, ENDED_TEXT + ".", m["comp"])
                count += 1
        if filler and ms and last_stop and not ms[-1].get("filler_only"):
            # idle tail (8 Nov 2026): carry on to the end of the window instead of ending at the last block
            tail = ms[-1].get("tail")
            if tail is None and ms[-1].get("teams"):                  # a club channel: no further match
                comp = ms[-1]["comp"]
                club = cname[:-len(comp)].strip() if comp and cname.endswith(comp) else cname
                tail = (TAIL_TITLE.format(comp=comp, days=FIXTURE_WINDOW_DAYS), TAIL_SUB,
                        TAIL_DESC.format(club=club, comp=comp, days=FIXTURE_WINDOW_DAYS), comp)
            if tail:
                t, end = max(ended_to, now), now + timedelta(days=TAIL_DAYS)
                while t < end:
                    b = min(t + timedelta(hours=TAIL_HOURS), end)
                    add_programme(tv, chan_id, t, b, tail[0], tail[1], tail[2], tail[3])
                    count += 1
                    t = b
    return tv, count


# 4K copies of the Premier League clubs' channels (30 Nov 2026, user): every channel of the 20 clubs in PL_TOKEN_CLUBS, in every competition
# (Prem, Champions League, Europa, Conference, Carabao, FA Cup), is copied under the same id + "4k" ("Arsenal.Prem.9rtt" -> "Arsenal.Prem.9rtt4k").
# The copy has the same programmes; the 4K sentence ends each description, and the "| This match is available on ..." part (the other channels) is dropped, so a stream that really is 4K UHD is linked by typing
# the id with "4k" on the end. Nothing else about the ids changes. The display name gets " 4K" so the copy can be told apart in any list.
FOUR_K_SUFFIX = ".4k"   # 2 Dec 2026 (user): the family token is dropped: "Arsenal.Prem.9rtt" -> "Arsenal.Prem.4k"
FOUR_K_TEXT = "This stream is broadcast in 4K UHD."      # 4 Dec 2026 (user): "with Dolby Digital 5.1 audio" dropped


def four_k_id(cid):
    """'Arsenal.Prem.9rtt' -> 'Arsenal.Prem.4k' (the 4-character family token is replaced by 4k; a trailing RunN is kept)."""
    m = re.fullmatch(r"(.+)\.[a-z0-9]{4}(Run\d+)?", cid)
    return (m.group(1) + FOUR_K_SUFFIX + (m.group(2) or "")) if m else cid + FOUR_K_SUFFIX


def add_4k_copies(tv):
    """(channels added, programmes added)"""
    exts = {v[1] for v in COMPETITIONS.values()} | {"FACup", "Carabao"}
    want = {club_id(club, ext) for club in PL_TOKEN_CLUBS for ext in exts}
    is_pl = lambda cid: any(cid == w or re.fullmatch(re.escape(w) + r"Run\d+", cid) for w in want)
    chans = [c for c in tv.findall("channel") if is_pl(c.get("id", ""))]
    ids = {c.get("id") for c in chans}
    last = max((i for i, el in enumerate(list(tv)) if el.tag == "channel"), default=-1)
    for k, c in enumerate(chans, 1):                              # new channels directly after the last channel (XMLTV: channels, then programmes)
        n = copy.deepcopy(c)
        n.set("id", four_k_id(c.get("id")))
        dn = n.find("display-name")
        if dn is not None and dn.text:
            dn.text = f"{dn.text} 4K"
        tv.insert(last + k, n)
    added = 0
    for p in [p for p in tv.findall("programme") if p.get("channel") in ids]:
        q = copy.deepcopy(p)
        q.set("channel", four_k_id(p.get("channel")))
        d = q.find("desc")
        if d is None:
            d = ET.SubElement(q, "desc", {"lang": "en"})
            q.remove(d)
            q.insert(list(q).index(q.find("title")) + 1 + (1 if q.find("sub-title") is not None else 0), d)
        base = (d.text or "").rstrip()
        if " | " in base:                                  # 30 Nov 2026 (user): the "This match is available on ..." part (the other channels) goes; the 4K line takes its place
            d.text = base.split(" | ", 1)[0].rstrip() + " | " + FOUR_K_TEXT
        else:
            d.text = (base + ("" if not base or base[-1] in ".!?" else ".") + " " if base else "") + FOUR_K_TEXT
        tv.append(q)
        added += 1
    return len(chans), added


def write_xml(tv, path):
    ET.indent(tv, space="  ")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
        if DOCTYPE:
            f.write('<!DOCTYPE tv SYSTEM "xmltv.dtd">\n')
        f.write(ET.tostring(tv, encoding="unicode") + "\n")
    root = ET.parse(path).getroot()          # prove the file is valid XMLTV
    if root.tag != "tv":
        sys.exit(f"ERROR: {path} did not write correctly")


def unique_path(path):
    folder, name = os.path.split(path)
    stem, ext = os.path.splitext(name)
    while True:
        stamp = datetime.now(LONDON).strftime("%Y%m%d-%H%M%S")
        candidate = os.path.join(folder, f"{stem}_{stamp}_{uuid.uuid4().hex[:6]}{ext}")
        if not os.path.exists(candidate):
            return candidate


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="XMLTV guide of football fixtures from ESPN.")
    ap.add_argument("--out", default=OUTPUT_NAME,
                    help="base output name (default football_epg.xml)")
    ap.add_argument("--unique", action="store_true",
                    help="add date-time and a random code to the file name instead of overwriting")
    ap.add_argument("--fixed-name", action="store_true", help=argparse.SUPPRESS)  # old flag, now default
    ap.add_argument("--from", dest="start", help="start date YYYY-MM-DD (default today)")
    ap.add_argument("--days", type=int, default=10,
                    help="days to cover including today (default 10; 0 = to 30 June)")
    ap.add_argument("--minutes", type=int, default=120, help="match length (default 120)")
    ap.add_argument("--suffix", type=int, default=None,
                    help="run ids with this run number forced (12 -> Brentford.PremRun12); later runs continue from it")
    ap.add_argument("--run-ids", action="store_true",
                    help="fresh ids with a run number (Brentford.PremRun3), e.g. when kick-off times change")
    ap.add_argument("--fixed-ids", action="store_true", help=argparse.SUPPRESS)   # old flag, now default
    ap.add_argument("--english-only", action="store_true",
                    help="only English clubs' channels (no non-English UEFA clubs)")
    ap.add_argument("--no-filler", action="store_true",
                    help="no 'Next: ...' programmes before each match")
    ap.add_argument("--filler-hours", type=int, default=2, choices=[0, 1, 2, 3, 4, 6, 8, 12],
                    help="longest filler block in hours (default 2, as PlaylistLabs skips "
                         "long programmes; 0 = one block per gap)")
    ap.add_argument("--filler-style", choices=["plain", "next"], default="plain",
                    help="filler titles: plain = 'Brentford v Liverpool (Sat 17 Oct, 15:00)' "
                         "(default), next = 'Next: Brentford v Liverpool - Sat 17 Oct, 15:00'")
    ap.add_argument("--countdown", action="store_true",
                    help="add '- kick-off in 2d 23h' to each filler block's title")
    ap.add_argument("--no-doctype", action="store_true",
                    help="leave out the <!DOCTYPE tv SYSTEM \"xmltv.dtd\"> line")
    ap.add_argument("--channel-list", metavar="CSV",
                    help="also write a list of channel ids and names to this CSV file")
    args = ap.parse_args()
    global FILLER_HOURS, DOCTYPE, FILLER_STYLE, COUNTDOWN
    COUNTDOWN = args.countdown
    FILLER_STYLE = args.filler_style
    FILLER_HOURS = args.filler_hours
    DOCTYPE = not args.no_doctype

    today = datetime.now(LONDON).date()
    start = date.fromisoformat(args.start) if args.start else today
    end = (start + timedelta(days=args.days - 1) if args.days
           else date(start.year + (1 if start.month >= 7 else 0), 6, 30))
    print(f"Fixtures from {start} to {end} (Europe/London)\n")

    english = fetch_english_clubs()
    if not english:
        sys.exit("No English clubs found - ESPN may be unreachable or changed its API.")
    if NO_MATCH_CHANNELS and not args.english_only:
        OTHER_CLUBS.update(fetch_other_league_clubs())
    events = fetch_events(start, end)
    try:
        fetch_next_matches(end + timedelta(days=1))
    except Exception as e:                          # never let the extra look-ahead stop the run
        print(f"  NOTE: next-match look-ahead not read ({e})")
    matches = collect_matches(events, args.minutes)
    add_tv_listings(matches)
    add_prime(matches)
    add_free_to_air(matches)
    add_platform_summary(matches)                  # 16 Nov 2026 (user): every platform in one sentence when there are 2+
    add_uefa_note(matches)                         # 23 Nov 2026 (user): Champions / Europa / Conference League matches end with a pointer to the UEFA Competitions section
    if not (args.run_ids or args.suffix is not None):
        run_no, suffix = None, ""
    else:
        run_no = args.suffix if args.suffix is not None else load_last_run() + 1
        suffix = f"Run{run_no}"
    channels = build_channels(matches, english, suffix, args.english_only)
    if not channels:
        sys.exit("No fixtures found in this date range - try a longer --days.")

    tv, count = build_xmltv(channels, filler=not args.no_filler)
    n4k, p4k = add_4k_copies(tv)
    print(f"4K copies (ids ending {FOUR_K_SUFFIX}): {n4k} channel(s), {p4k} programme(s)")
    count += p4k
    if args.unique:
        out_path = unique_path("football_epg.xml" if args.out == OUTPUT_NAME else args.out)
    else:
        out_path = args.out
    write_xml(tv, out_path)
    if run_no is not None:
        save_last_run(run_no)

    if args.channel_list:
        with open(args.channel_list, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["channel_id", "name", "matches"])
            for chan_id, name, _, ms in channels:
                w.writerow([chan_id, name, "; ".join(f"{m['title']} ({m['when']})" for m in ms)])
        print(f"Channel list: {args.channel_list}")

    print(f"\nWrote {out_path}: {len(channels)} channels, {count} programmes")
    print(f"Example channel id: {channels[0][0]}"
          + (f"  (link channels to ids ending in Run{run_no})" if run_no is not None else ""))


if __name__ == "__main__":
    main()
