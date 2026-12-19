import json, sys, urllib.request
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
# usage: python3 plan.py KEY OPKEY   (free calls only: Odds API event lists + OddsPapi account check; 0 credits, 0 OddsPapi requests)
#        python3 plan.py KEY OPKEY --day=2026-12-20   (plan another day)
# Mirrors the live scanner: each :40 run (and each :10 run until the Dec 31 6 PM reset) with games 5-125 min out makes ONE OddsPapi
# request (NBA, CBB, NFL, CFB, NHL together; game lines + alt lines + player props). The Odds API is only the backup. MLB off until spring.
KEY, OPK = sys.argv[1], sys.argv[2]
DAY = next((a[6:] for a in sys.argv[3:] if a.startswith("--day=")), None)
EXTRA_END = datetime(2026, 12, 31, 17, 59, tzinfo=ZoneInfo("America/Chicago"))   # :10 scans turn themselves off here
LEAGUES = {"NFL": "americanfootball_nfl", "NBA": "basketball_nba", "NHL": "icehockey_nhl",
           "CBB": "basketball_ncaab", "CFB": "americanfootball_ncaaf"}
ON_OP = {"NFL", "NBA", "NHL", "CBB", "CFB"}
MN = {"Minnesota Vikings", "Minnesota Timberwolves", "Minnesota Wild", "Minnesota Twins"}
CT = ZoneInfo("America/Chicago"); OA = "https://api.the-odds-api.com/v4"
def get(u):
    req = urllib.request.Request(u, headers={"User-Agent": "edge-scanner"})
    with urllib.request.urlopen(req, timeout=30) as r: return json.load(r), r.headers
def ts(x): return datetime.fromisoformat(x.replace("Z", "+00:00"))
now = datetime.now(timezone.utc); nct = now.astimezone(CT)
real_now = nct
if DAY: nct = datetime.fromisoformat(DAY).replace(tzinfo=CT) if datetime.fromisoformat(DAY).date() != real_now.date() else real_now
_, h = get(f"{OA}/sports/?apiKey={KEY}")
credits = int(h.get("x-requests-remaining"))
try:
    a = get(f"https://api.oddspapi.io/v4/account?apiKey={OPK}")[0]["subscriptions"][0]
    op_left, op_lim = a["request_limit"] - a["request_count"], a["request_limit"]
except Exception as ex:
    op_left, op_lim = None, None; print(f"OddsPapi account check failed: {ex}")
nxt = datetime(nct.year + (nct.month == 12), nct.month % 12 + 1, 1, tzinfo=CT)
EVENTS = {lg: get(f"{OA}/sports/{ok}/events?apiKey={KEY}")[0] for lg, ok in LEAGUES.items()}
def slots(day):   # :40 runs, plus :10 runs until the Dec 31 reset (2:05 is results-only; no 9:xx run)
    hrs = range(10, 21) if day.weekday() >= 5 or day.day == 25 else range(14, 21)
    out = [day.replace(hour=x, minute=m, second=0, microsecond=0) for x in hrs for m in (10, 40)]
    return [t for t in out if t.minute == 40 or t < EXTRA_END]
ismn = lambda e: bool(MN & {e["home_team"], e["away_team"]})
def games_in(t, lg):
    a, b = t + timedelta(minutes=5), t + timedelta(minutes=125)
    return [e for e in EVENTS[lg] if a <= ts(e["commence_time"]).astimezone(CT) <= b]
op_today, mlb_credits, out = 0, 0, {}
for t in slots(nct):
    if t < nct - timedelta(minutes=3): continue
    parts = []; op_run = False
    for lg in LEAGUES:
        g = games_in(t, lg)
        if not g: continue
        op_run = True
        parts.append(f"{lg} {len(g)}{' ⭐' if any(map(ismn, g)) else ''}")
    op_today += op_run
    if parts: out[t] = parts
days_left = (nxt - real_now).days + 1
pace = (op_left - 3) / days_left if op_left is not None else 0
print(f"{nct:%a %b %-d} | OddsPapi requests left {op_left}/{op_lim} | days to reset {days_left} | pace ~{pace:.1f}/day | this day ~{op_today} | Odds API backup credits {credits}")
for t, parts in out.items(): print(f"{t:%-I:%M %p}: " + ", ".join(parts))
for lg, ev in EVENTS.items():
    g = [e for e in ev if ts(e["commence_time"]).astimezone(CT).date() == nct.date()]
    if g:
        first = min(ts(e["commence_time"]) for e in g).astimezone(CT)
        mn = [f"{e['away_team']} @ {e['home_team']} {ts(e['commence_time']).astimezone(CT):%-I:%M %p}" for e in g if ismn(e)]
        print(f"{lg}: {len(g)} games, first {first:%-I:%M %p}" + (f" | MN: {'; '.join(mn)}" if mn else ""))
early = [lg for lg, ev in EVENTS.items() for e in ev if ts(e["commence_time"]).astimezone(CT).date() == nct.date()
         and ts(e["commence_time"]).astimezone(CT) < slots(nct)[0] + timedelta(minutes=5)]
if early: print("starting before the first scan (not scanned): " + ", ".join(f"{lg} {early.count(lg)}" for lg in dict.fromkeys(early)))
