"""Edge scanner: Pinnacle (sharp price) vs Polymarket US + Kalshi (where Johnny bets). Alert only, never bets.
usage: python3 scan.py ODDSAPI_KEY ODDSPAPI_KEY [--dry] [--opfile=cached.json] [--hi=HOURS]
  1. WINDOW   which games start 5-125 min from now (free Odds API event list; nothing in window -> "pulling: nothing")
  2. PINNACLE one OddsPapi request = every league's game lines + alternate lines + player props
              (backup if OddsPapi fails or is nearly out: The Odds API, game lines only, 3 credits per league)
  3. COMPARE  every matching line on Polymarket and Kalshi (both free), after fees
  4. PICK     best line per game per market, save fair.json / alerts.json / paper.json, print summary
"""
import json, math, re, sys, time, unicodedata, urllib.request
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

# ============ SETTINGS ============
OA_KEY, OP_KEY, ARGS = sys.argv[1], sys.argv[2], sys.argv[3:]
DRY = "--dry" in ARGS
OPFILE = next((a[9:] for a in ARGS if a.startswith("--opfile=")), None)    # testing: cached OddsPapi response (0 requests)
HI_H = next((float(a[5:]) for a in ARGS if a.startswith("--hi=")), None)    # testing: wider window in hours
CT = ZoneInfo("America/Chicago")
OA, OP = "https://api.the-odds-api.com/v4", "https://api.oddspapi.io/v4"
PM, KA = "https://gateway.polymarket.us", "https://api.elections.kalshi.com/trade-api/v2"
#          Odds API key            OddsPapi id  Polymarket slug/sport    Kalshi prefix
LEAGUES = {"NFL": ("americanfootball_nfl", 31,    "nfl", "football",   "KXNFL"),
           "NBA": ("basketball_nba",       132,   "nba", "basketball", "KXNBA"),
           "NHL": ("icehockey_nhl",        234,   "nhl", "hockey",     "KXNHL"),
           "CBB": ("basketball_ncaab",     648,   "cbb", "basketball", "KXNCAAMB"),
           "CFB": ("americanfootball_ncaaf", 27625, "cfb", "football", "KXNCAAF")}   # max 5 per OddsPapi request; MLB in spring = 2nd request
MN = {"Minnesota Vikings", "Minnesota Timberwolves", "Minnesota Wild", "Minnesota Twins"}
TAKE_MIN, POST_MIN, CHECK = 0.02, 0.03, 0.07   # game lines: take the ask at >= 2% after fee; rest a limit at >= 3%; > 7% = check news first
PROP_MIN = 0.04                                # player props: paper-only research, take the ask at >= 4% after fee (Pinnacle prop vig ~7%)
OP_RESERVE, OA_RESERVE = 3, 30                 # keep a few OddsPapi requests / Odds API credits untouched
K_TAKER, K_MAKER = 0.07, 0.0175                # Kalshi fee coefficients (Polymarket's comes with each market)
# Pinnacle player props on OddsPapi: market id = first_id + 2*(line - first_line); Over outcome id = market id, Under = id + 1
PROP_IDS = {"receiving yards": [(148559, 300, 0.5), (1423850, 100, 300.5)], "receptions": [(14408, 10, 0.5), (1423220, 15, 10.5)],
            "rushing yards": [(145746, 191, 9.5), (1424050, 9, 0.5), (1424068, 100, 200.5)], "touchdowns": [(148549, 5, 0.5), (1424390, 2, 5.5)],
            "passing yards": [(144653, 300, 100.5), (1423250, 100, 0.5), (1423450, 200, 400.5)], "passing TDs": [(14396, 3, 0.5), (1424380, 5, 3.5)],
            "pass attempts": [(145284, 70, 0.5), (1424268, 10, 70.5)], "completions": [(145424, 70, 0.5), (1424288, 10, 70.5)],
            "rush attempts": [(146167, 50, 0.5), (1424308, 10, 50.5)], "interceptions": [(14402, 3, 0.5), (1424364, 5, 3.5)],
            "rush+rec yards": [(1441150, 300, 0.5)],
            "points": [(111678, 42, 4.5)], "rebounds": [(111762, 15, 0.5)], "assists": [(111888, 15, 0.5)], "threes": [(111792, 8, 0.5)],
            "pts+reb+ast": [(111808, 40, 10.5)], "steals": [(112174, 10, 0.5)], "blocks": [(112194, 10, 0.5)],
            "goals": [(15124, 3, 0.5)], "hockey assists": [(15118, 3, 0.5)], "hockey points": [(15130, 3, 0.5)], "shots on goal": [(15136, 9, 0.5)]}
PROP_OF_ID = {fid + 2 * i: (stat, first + i) for stat, runs in PROP_IDS.items() for fid, n, first in runs for i in range(n)}
PM_PROP = {"football_player_receiving_yards": "receiving yards", "football_player_receptions": "receptions", "football_player_rushing_yards": "rushing yards",
           "football_player_touchdowns": "touchdowns", "football_player_passing_yards": "passing yards", "football_player_passing_touchdowns": "passing TDs",
           "football_player_passing_attempts": "pass attempts", "football_player_passing_completions": "completions",
           "football_player_rushing_attempts": "rush attempts", "football_player_interceptions_thrown": "interceptions",
           "football_player_scrimmage_yards": "rush+rec yards", "basketball_player_points": "points", "basketball_player_rebounds": "rebounds",
           "basketball_player_assists": "assists", "basketball_player_threes": "threes", "basketball_player_points_rebounds_assists": "pts+reb+ast",
           "basketball_player_steals": "steals", "basketball_player_blocks": "blocks", "hockey_player_goals": "goals",
           "hockey_player_assists": "hockey assists", "hockey_player_points": "hockey points"}
K_PROP = {"NFL": {"KXNFLRECYDS": "receiving yards", "KXNFLRSHYDS": "rushing yards", "KXNFLPASSYDS": "passing yards", "KXNFLREC": "receptions",
                  "KXNFLTD": "touchdowns", "KXNFLPASSTDS": "passing TDs", "KXNFLRRYDS": "rush+rec yards"},
          "NBA": {"KXNBAPTS": "points", "KXNBAREB": "rebounds", "KXNBAAST": "assists", "KXNBA3PT": "threes", "KXNBAPRA": "pts+reb+ast"},
          "NHL": {"KXNHLGOAL": "goals", "KXNHLAST": "hockey assists", "KXNHLPTS": "hockey points"}}

# ============ HELPERS ============
def get(u):                        # 429 "too many requests": wait 2s, 4s, 6s and retry (never retries OddsPapi, so no request is wasted)
    for i in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "edge-scanner"}), timeout=40) as r: return json.load(r), r.headers
        except urllib.error.HTTPError as e:
            if e.code != 429 or i == 3 or u.startswith(OP): raise
            time.sleep(2 * (i + 1))
def ts(x): return datetime.fromisoformat(x.replace("Z", "+00:00"))
def norm(s): return re.sub(r"[^a-z0-9 ]", "", unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower().replace("st.", "st")).strip()
def person(s):                     # "Smith, DeVonta" / "Joe Milton III" / "Nikola Jokić" -> "devonta smith" / "joe milton" / "nikola jokic"
    if "," in s: last, first = s.split(",", 1); s = first + " " + last
    return " ".join(w for w in norm(s).split() if w not in ("jr", "sr", "ii", "iii", "iv"))
def display(s): return " ".join(reversed([x.strip() for x in s.split(",", 1)])) if "," in s else s
def devig(d1, d2):                 # decimal odds -> fair probabilities, Shin method (doesn't overrate underdogs)
    q1, q2 = 1 / d1, 1 / d2; S, lo, hi = q1 + q2, 0.0, 0.4
    sh = lambda q, z: ((z * z + 4 * (1 - z) * q * q / S) ** 0.5 - z) / (2 * (1 - z))
    for _ in range(60):
        z = (lo + hi) / 2
        if sh(q1, z) + sh(q2, z) > 1: lo = z
        else: hi = z
    return sh(q1, z), sh(q2, z)
def am2dec(a): return 1 + (a / 100 if a > 0 else 100 / -a)
def kfee(p, th=K_TAKER):           # Kalshi fee per contract on a $1 order, rounded up to the cent per order
    c = max(1, int(1 / p)); return math.ceil(round(th * c * p * (1 - p) * 100, 6)) / 100 / c

# ============ 1. WINDOW ============
now = datetime.now(timezone.utc); nct = now.astimezone(CT)
first_run = nct.hour == (10 if nct.weekday() >= 5 or nct.day == 25 else 14)
alert_from = now + timedelta(minutes=5 if first_run else 65)   # 65-125 min = first look; 5-65 = late look (also records closing prices)
lo, hi = now + timedelta(minutes=5), now + timedelta(minutes=125)
if HI_H: hi = now + timedelta(hours=HI_H)
_, h = get(f"{OA}/sports/?apiKey={OA_KEY}")
oa_left = int(h.get("x-requests-remaining"))
SCHED = {lg: [e for e in get(f"{OA}/sports/{v[0]}/events?apiKey={OA_KEY}")[0] if lo <= ts(e["commence_time"]) <= hi] for lg, v in LEAGUES.items()}
SCHED = {lg: g for lg, g in SCHED.items() if g}
print(f"window {lo.astimezone(CT):%a %-I:%M %p}-{hi.astimezone(CT):%-I:%M %p} CT | Odds API credits {oa_left}")
print("pulling: " + (", ".join(f"{lg} {len(g)}" for lg, g in SCHED.items()) if SCHED else "nothing"))
if DRY or not SCHED: sys.exit(0)

# ============ 2. PINNACLE PRICES ============
notes, fairs, GAMES = [], [], []   # GAMES: dict(lg, home, away, start, lines={(kind, side, line): [fair, alt]}, props={(player, stat, line): (fair_over, name)})
def add_line(g, kind, a, b, alt):  # a, b = (side, line, decimal odds) of the two outcomes
    fa, fb = devig(a[2], b[2])
    for (side, line, _), f in ((a, fa), (b, fb)):
        k = (kind, norm(side), line)
        if alt and k in g["lines"] and not g["lines"][k][1]: continue     # main line wins over an alt copy
        g["lines"][k] = [f, alt]
def from_oddspapi(raw):
    lg_of = {v[1]: lg for lg, v in LEAGUES.items()}
    for f in raw:
        b, lg = (f.get("bookmakerOdds") or {}).get("pinnacle"), lg_of.get(f.get("tournamentId"))
        if not lg or f.get("statusId") != 0 or not b or not b.get("bookmakerIsActive") or b.get("suspended"): continue
        H, A = f["participant1Name"], f["participant2Name"]               # participant 1 = home
        g = dict(lg=lg, home=H, away=A, start=ts(f["startTime"]), lines={}, props={})
        for mid, m in b.get("markets", {}).items():
            path = m.get("bookmakerMarketId", ""); kind = path.rsplit("/", 1)[-1]
            if not m.get("marketActive", True): continue
            if kind in ("moneyline", "spreads", "totals"):
                if "/0/" not in path: continue                              # full game only
                px = {p["bookmakerOutcomeId"]: p["price"] for o in m["outcomes"].values() for p in o["players"].values() if p.get("active", True) and (p.get("price") or 0) > 1}
                if len(px) != 2: continue
                alt = not path.startswith("line/")
                try:
                    if kind == "moneyline": add_line(g, "h2h", (H, None, px["home"]), (A, None, px["away"]), alt)
                    else:
                        (o1, d1), (o2, d2) = px.items(); x1, s1 = o1.split("/"); x2, s2 = o2.split("/")
                        if kind == "spreads":   # "x/home" = home team at x, away at -x
                            hx = float(x1) if s1 == "home" else float(x2)
                            add_line(g, "spreads", (H, hx, d1 if s1 == "home" else d2), (A, -hx, d2 if s1 == "home" else d1), alt)
                        else: add_line(g, "totals", ("Over", float(x1), d1 if s1 == "over" else d2), ("Under", float(x1), d2 if s1 == "over" else d1), alt)
                except Exception: continue
            elif int(mid) in PROP_OF_ID:                                    # player prop
                stat, line = PROP_OF_ID[int(mid)]; by = {}
                for oid, o in m["outcomes"].items():
                    for p in o["players"].values():
                        if p.get("playerName") and p.get("active", True) and (p.get("price") or 0) > 1:
                            by.setdefault(p["playerName"], {})["over" if int(oid) == int(mid) else "under"] = p["price"]
                for name, s in by.items():
                    if len(s) == 2: g["props"][(person(name), stat, line)] = (devig(s["over"], s["under"])[0], display(name))
        GAMES.append(g)
def from_oddsapi(lg):              # backup: game lines only, 3 credits per league
    games, _ = get(f"{OA}/sports/{LEAGUES[lg][0]}/odds/?apiKey={OA_KEY}&bookmakers=pinnacle&markets=h2h,spreads,totals&oddsFormat=american")
    for e in games:
        bk = [b for b in e.get("bookmakers", []) if b["key"] == "pinnacle"]
        if not bk: continue
        g = dict(lg=lg, home=e["home_team"], away=e["away_team"], start=ts(e["commence_time"]), lines={}, props={})
        for m in bk[0]["markets"]:
            if len(m["outcomes"]) == 2 and now - ts(m["last_update"]) < timedelta(minutes=20):
                a, b = m["outcomes"]; add_line(g, m["key"], (a["name"], a.get("point"), am2dec(a["price"])), (b["name"], b.get("point"), am2dec(b["price"])), False)
        GAMES.append(g)
source, op_left = "OddsPapi", None
try:
    if OPFILE: raw = json.load(open(OPFILE))
    else:
        a = get(f"{OP}/account?apiKey={OP_KEY}")[0]["subscriptions"][0]   # free call
        op_left = a["request_limit"] - a["request_count"]
        if op_left <= OP_RESERVE: raise RuntimeError(f"only {op_left} requests left")
        raw = get(f"{OP}/odds-by-tournaments?tournamentIds={','.join(str(LEAGUES[lg][1]) for lg in SCHED)}&bookmaker=pinnacle&verbosity=3&apiKey={OP_KEY}")[0]
        op_left -= 1
    from_oddspapi(raw)
except Exception as ex:
    notes.append(f"OddsPapi failed, using The Odds API backup: {ex}"); source, GAMES = "The Odds API (backup)", []
    for lg in SCHED:
        if oa_left - 3 >= OA_RESERVE: from_oddsapi(lg); oa_left -= 3
        else: notes.append(f"Odds API backup too low for {lg} ({oa_left} credits)")
GAMES = [g for g in GAMES if lo <= g["start"] <= hi]
for g in GAMES:                     # closing prices are recorded from these (games starting within 65 min)
    gm, closing = f"{g['away']} @ {g['home']}", g["start"] - now <= timedelta(minutes=65)
    for (kind, side, line), (f, alt) in g["lines"].items():
        nm = g["home"] if side == norm(g["home"]) else g["away"] if side == norm(g["away"]) else side.capitalize()
        label = nm if kind == "h2h" else f"{nm} {line:+g}" if kind == "spreads" else f"{nm} {line:g}"
        fairs.append(dict(league=g["lg"], market=kind + (" (alt)" if alt else ""), side=label, game=gm, start_ct=g["start"].astimezone(CT).isoformat(), fair=round(f, 4), closing=closing))
    for (p, stat, line), (f, name) in g["props"].items():
        for ou, ff in (("Over", f), ("Under", 1 - f)):
            fairs.append(dict(league=g["lg"], market="prop", side=f"{name} {ou} {line:g} {stat}", game=gm, start_ct=g["start"].astimezone(CT).isoformat(), fair=round(ff, 4), closing=closing))
print(f"sharp source: {source}" + (f" ({op_left} OddsPapi requests left)" if op_left is not None else "") + f" | {len(GAMES)} games, {sum(len(g['lines']) for g in GAMES)} line sides, {sum(len(g['props']) for g in GAMES)} prop lines")

# ============ 3. COMPARE ON POLYMARKET + KALSHI ============
rows = []
def add_row(g, venue, kind, label, fair, buy, bid, fee_fn, post_fee_fn, slug, long, alt=False, prop=False, depth=None, contract=None, group=None):
    if not (0 < buy < 1): return
    take = fair - buy - fee_fn(buy)
    mx = max([c / 100 for c in range(1, 100) if fair - c / 100 - fee_fn(c / 100) >= TAKE_MIN], default=None)
    post_px = round(bid + 0.01, 2)                                  # front of the line, unless that leaves < 3%: then highest price that keeps 3%
    if fair - post_px - post_fee_fn(post_px) < POST_MIN: post_px = int((fair - POST_MIN) * 100) / 100
    post = fair - post_px - post_fee_fn(post_px) if bid <= post_px < buy and not prop else -1
    rows.append(dict(lg=g["lg"], game=f"{g['away']} @ {g['home']}", start=f"{g['start'].astimezone(CT):%a %-I:%M %p} CT",
                     mn=bool(MN & {g["home"], g["away"]}), late=g["start"] < alert_from, kind=kind + (" (alt)" if alt else ""), base=kind,
                     side=label, venue=venue, slug=slug, long=long, fair=round(fair, 4), ask=buy, bid=bid, fee=round(fee_fn(buy), 4), take=round(take, 4),
                     max=mx, post_px=post_px, post=round(post, 4), prop=prop, depth_usd=depth, contract=contract,
                     group=(f"{g['away']} @ {g['home']}", group or kind)))   # one alert per group: game + market (props: game + player + stat)
# --- Polymarket ---
def pm_team(s, g):                 # Polymarket market side -> "home"/"away" team name of g, or None
    t = s.get("team") or {}; nm, al = norm(t.get("name", "")), norm(t.get("alias") or "")
    if not nm: return None
    for full in (g["home"], g["away"]):
        o = norm(full)
        if o == nm or o == f"{nm} {al}".strip() or (al and o.endswith(" " + al) and o.split()[0] == nm.split()[0]) \
           or (len(nm.split()) > 1 and o.split()[0] == nm.split()[0] and o.split()[-1] == nm.split()[-1]): return full
    if g["lg"] in ("NBA", "NHL", "NFL"):
        for full in (g["home"], g["away"]):
            if norm(full).split()[-1] == nm.split()[-1]: return full
    return None
for lg in SCHED:
    gs = [g for g in GAMES if g["lg"] == lg]
    if not gs: continue
    slug, sport = LEAGUES[lg][2], LEAGUES[lg][3]
    try:
        pev = []
        for off in (0, 200, 400):
            ch = get(f"{PM}/v2/leagues/{slug}/events?limit=200&offset={off}")[0].get("events", []); pev += ch
            if len(ch) < 200: break
    except Exception as ex: notes.append(f"Polymarket {lg} list failed: {ex}"); continue
    for g in gs:
        ev = next((e for e in pev if abs(ts(e["startTime"]) - g["start"]) <= timedelta(hours=3)
                   and {g["home"], g["away"]} <= {pm_team(s, g) for m in e.get("markets", []) for s in m.get("marketSides", []) if s.get("team")}), None)
        if not ev: notes.append(f"no Polymarket match: {g['away']} @ {g['home']}"); continue
        try: markets = get(f"{PM}/v1/events/slug/{ev['slug']}")[0]["event"]["markets"]
        except Exception as ex: notes.append(f"Polymarket event failed {ev['slug']}: {ex}"); continue
        for m in markets:
            smt = m.get("sportsMarketType", "")
            if not m.get("active") or m.get("closed"): continue
            try: bid, ask = float(m["bestBidQuote"]["value"]), float(m["bestAskQuote"]["value"])
            except Exception: continue
            if not (0 < bid < ask < 1): continue
            th = float(m.get("feeCoefficient") or 0.11); fee = lambda p, th=th: th * p * (1 - p); line = m.get("line")
            kind = {f"{sport}_team_full_game_winner": "h2h", f"{sport}_team_full_game_total": "totals", f"{sport}_team_full_game_spread": "spreads"}.get(smt)
            for s in m["marketSides"] if kind else []:
                lng = s["long"]; buy, bbid = (ask, bid) if lng else (round(1 - bid, 4), round(1 - ask, 4))
                if kind == "totals": key, label = ("totals", norm(s["description"]), line), f"{s['description']} {line:g}"
                else:
                    team = pm_team(s, g)
                    if not team: continue
                    sl = None if kind == "h2h" else (line if lng else -line)
                    key, label = (kind, norm(team), sl), team if kind == "h2h" else f"{team} {sl:+g}"
                if key in g["lines"]:
                    f, alt = g["lines"][key]; add_row(g, "Polymarket", kind, label, f, buy, bbid, fee, lambda p: 0, m["slug"], lng, alt)
            stat = PM_PROP.get(smt)        # player prop: "Will X record at least N ..." = Over N-0.5 (YES) / Under (NO)
            q = re.match(r"Will (.+?) (?:record|throw) (?:at least )?(\d+)", m.get("question") or "")
            if stat and q and line is not None:
                k = (person(q.group(1)), stat, float(line) - 0.5)
                if k in g["props"]:
                    f, name = g["props"][k]
                    add_row(g, "Polymarket", "prop", f"{name} Over {k[2]:g} {stat}", f, ask, bid, fee, fee, m["slug"], True, prop=True, group=f"{name} {stat}")
                    add_row(g, "Polymarket", "prop", f"{name} Under {k[2]:g} {stat}", 1 - f, round(1 - bid, 4), round(1 - ask, 4), fee, fee, m["slug"], False, prop=True, group=f"{name} {stat}")
# --- Kalshi ---
def kevents(series):
    out, cur = [], ""
    for _ in range(8):
        d = get(f"{KA}/events?series_ticker={series}&status=open&with_nested_markets=true&limit=200" + (f"&cursor={cur}" if cur else ""))[0]
        out += d.get("events", []); cur = d.get("cursor")
        if not cur: break
    return out
def kname(kn, g):                  # Kalshi short team name ("San Antonio", "Los Angeles L", "Youngstown St.") -> g's home/away name
    n, hits = norm(kn).replace(" state", " st"), []
    for full in (g["home"], g["away"]):
        t, w = norm(full).replace(" state", " st"), n.split()
        if len(w) > 1 and len(w[-1]) == 1:
            c = " ".join(w[:-1])
            if t.startswith(c + " ") and t[len(c) + 1:].startswith(w[-1]): hits.append(full)
        elif t == n or (t.startswith(n + " ") and t[len(n) + 1:].split()[0] != "st"): hits.append(full)
    return hits[0] if len(hits) == 1 else None
def kbook(m, side):                # (ask, bid, $ at ask) for buying YES or NO
    p = side.lower()
    try: buy, bid = float(m[f"{p}_ask_dollars"]), float(m[f"{p}_bid_dollars"])
    except Exception: return None
    try: dep = round(float(m["yes_ask_size_fp" if side == "Yes" else "yes_bid_size_fp"]) * buy)
    except Exception: dep = None
    return buy, bid, dep
for lg in SCHED:
    gs = [g for g in GAMES if g["lg"] == lg]
    if not gs: continue
    pre = LEAGUES[lg][4]
    try:
        kg = kevents(pre + "GAME"); ks = {e["event_ticker"].split("-", 1)[1]: e for e in kevents(pre + "SPREAD")}
        kt = {e["event_ticker"].split("-", 1)[1]: e for e in kevents(pre + "TOTAL")}
    except Exception as ex: notes.append(f"Kalshi {lg} list failed: {ex}"); kg = []
    for g in gs:                   # game lines
        hit = None
        for e in kg:
            ms = e.get("markets", [])
            if len(ms) != 2 or not timedelta(0) <= ts(ms[0]["expected_expiration_time"]) - g["start"] <= timedelta(hours=6): continue
            codes = {m["ticker"].rsplit("-", 1)[1]: m["yes_sub_title"] for m in ms}
            names = {c: kname(k, g) for c, k in codes.items()}
            got = [v for v in names.values() if v]
            if len(got) == 1:      # one name matched: accept the other if the names share a real word
                rest = g["home"] if got[0] == g["away"] else g["away"]; kn = next(k for c, k in codes.items() if not names[c])
                if {w for w in set(norm(rest).split()) & set(norm(kn).split()) if len(w) > 2} or norm(kn).replace(" ", "") in norm(rest).replace(" ", ""):
                    names = {c: v or rest for c, v in names.items()}
            if None not in names.values() and set(names.values()) == {g["home"], g["away"]}:
                suf = e["event_ticker"].split("-", 1)[1]; hit = (names, e, ks.get(suf), kt.get(suf)); break
        if not hit: notes.append(f"no Kalshi match: {g['away']} @ {g['home']}"); continue
        names, ge, se, te = hit; other = {g["home"]: g["away"], g["away"]: g["home"]}
        for kind, e in (("h2h", ge), ("spreads", se), ("totals", te)):
            for m in (e or {}).get("markets", []):
                if m.get("status") != "active": continue
                code, x = m["ticker"].rsplit("-", 1)[1], m.get("floor_strike")
                if kind == "h2h":
                    t = names.get(code)
                    if not t: continue
                    sides = [((kind, norm(t), None), t, "Yes"), ((kind, norm(other[t]), None), other[t], "No")]
                elif kind == "spreads":
                    t = names.get(code.rstrip("0123456789"))
                    if not t or x is None: continue
                    sides = [((kind, norm(t), -x), f"{t} {-x:+g}", "Yes"), ((kind, norm(other[t]), x), f"{other[t]} {x:+g}", "No")]
                else:
                    if x is None: continue
                    sides = [((kind, "over", x), f"Over {x:g}", "Yes"), ((kind, "under", x), f"Under {x:g}", "No")]
                for key, label, side in sides:
                    bk = kbook(m, side)
                    if key in g["lines"] and bk:
                        f, alt = g["lines"][key]
                        add_row(g, "Kalshi", kind, label, f, bk[0], bk[1], kfee, lambda p: kfee(p, K_MAKER), m["ticker"], side == "Yes", alt,
                                depth=bk[2], contract=f"{side.upper()} on '{m.get('title') or m.get('yes_sub_title')}'")
    props = {k: (g, v) for g in gs for k, v in g["props"].items()}   # player props: match by player + stat + line (strike X.5 = Over X.5)
    for series, stat in K_PROP.get(lg, {}).items() if props else []:
        try: evs = kevents(series)
        except Exception as ex: notes.append(f"Kalshi {series} failed: {ex}"); continue
        for e in evs:
            for m in e.get("markets", []):
                if m.get("status") != "active" or m.get("floor_strike") is None: continue
                k = (person((m.get("title") or m.get("yes_sub_title") or "").split(":")[0]), stat, float(m["floor_strike"]))
                if k not in props: continue
                g, (f, name) = props[k]
                for side, ou, ff in (("Yes", "Over", f), ("No", "Under", 1 - f)):
                    bk = kbook(m, side)
                    if bk: add_row(g, "Kalshi", "prop", f"{name} {ou} {k[2]:g} {stat}", ff, bk[0], bk[1], kfee, kfee, m["ticker"], side == "Yes",
                                   prop=True, depth=bk[2], contract=f"{side.upper()} on '{m.get('title')}'", group=f"{name} {stat}")

# ============ 3b. HOME/AWAY CHECK (added Dec 19, approved) ============
# OddsPapi sometimes pairs Pinnacle's "home" price with the wrong team (George Mason @ Towson, Dec 19: fake 35-38% edges).
# If an exchange moneyline mid sits far from our fair but close to the flipped fair, the pairing is flipped:
# skip that game's moneyline + spreads (totals don't depend on home/away) and keep them out of fair.json so no closing price is written from them.
FLIP_GAP, FLIP_FIT = 0.20, 0.10
flipped = set()
for r in rows:
    if r["base"] == "h2h":
        mid = (r["ask"] + r["bid"]) / 2
        if abs(r["fair"] - mid) > FLIP_GAP and abs((1 - r["fair"]) - mid) < FLIP_FIT: flipped.add(r["game"])
if flipped:
    rows = [r for r in rows if not (r["game"] in flipped and r["base"] in ("h2h", "spreads"))]
    fairs = [x for x in fairs if not (x["game"] in flipped and x["market"].split(" ")[0] in ("h2h", "spreads"))]
    for gm in sorted(flipped): notes.append(f"skipped moneyline + spreads, Pinnacle home/away looks flipped: {gm}")

# ============ 4. PICK + SAVE ============
checks = [r for r in rows if not r["prop"] and r["take"] >= CHECK]
bets = [r for r in rows if not r["prop"] and TAKE_MIN <= r["take"] < CHECK]
posts = [r for r in rows if not r["prop"] and r["take"] < TAKE_MIN and r["post"] >= POST_MIN]
propr = [r for r in rows if r["prop"] and r["take"] >= PROP_MIN]
seen = set()                        # one alert per game + market (props: per player + stat), best line across both sites
for grp in (checks, bets, posts, propr):
    best = {}
    for r in grp:
        k = r["group"]
        if k not in seen and (k not in best or (r["take"], r["post"]) > (best[k]["take"], best[k]["post"])): best[k] = r
    seen |= set(best); grp[:] = sorted(best.values(), key=lambda r: (not r["mn"], -r["take"], -r["post"]))
for r in bets + checks + posts + propr:   # $ available at the price (Kalshi already has it)
    if r["venue"] == "Polymarket":
        try:
            b = get(f"{PM}/v1/markets/{r['slug']}/book")[0]["marketData"]; lvl = (b.get("offers") if r["long"] else b.get("bids")) or []
            r["depth_usd"] = round(float(lvl[0]["qty"]) * r["ask"]) if lvl else 0
        except Exception: pass
json.dump(fairs, open("fair.json", "w"), indent=1)
json.dump({"take": bets, "post": posts, "check": checks, "prop": propr}, open("alerts.json", "w"), indent=1)
paper = [[nct.strftime("%Y-%m-%d %H:%M"), r["game"], r["start"], r["lg"], r["kind"], r["side"], ("LATE " if r["late"] else "") + typ,
          r["post_px"] if typ == "POST" else round(r["ask"] + r["fee"], 4), r["fair"], r["slug"], "Yes" if r["long"] else "No", r["depth_usd"], r["venue"]]
         for typ, grp in (("TAKE", bets), ("POST", posts), ("CHECK", checks), ("PROP", propr)) for r in grp]
json.dump(paper, open("paper.json", "w"))
def show(r, mode="take"):
    s = f"{r['venue']}{' [buy ' + r['contract'] + ']' if r.get('contract') else ''} | {'LATE ' if r['late'] else ''}{'MN ' if r['mn'] else ''}{r['lg']} {r['kind']} | {r['side']} | {r['game']}, {r['start']} | fair {r['fair']:.1%}"
    if mode == "post": return s + f" | POST limit {r['post_px']*100:.0f}c (edge {r['post']:+.1%}; ask now {r['ask']*100:.0f}c)"
    return s + f" | TAKE at {r['ask']*100:.0f}c (max {(r['max'] or 0)*100:.0f}c), fee {r['fee']*100:.1f}c, edge after fee {r['take']:+.1%}, ${r['depth_usd']} at that price"
print(f"compared: {sum(not r['prop'] for r in rows)} game-line sides + {sum(r['prop'] for r in rows)} prop sides in {len({r['game'] for r in rows})} games "
      f"({sum(r['venue'] == 'Kalshi' for r in rows)} Kalshi)")
for r in sorted((r for r in rows if not r["prop"]), key=lambda r: -r["take"])[:3]: print("  closest: " + show(r))
print("TAKE (>= 2% after fee):" if bets else "TAKE: none"); [print("  " + show(r)) for r in bets]
print("POST (resting limit, >= 3%):" if posts else "POST: none"); [print("  " + show(r, "post")) for r in [x for x in posts if x["mn"]] + [x for x in posts if not x["mn"]][:5]]
print("CHECK NEWS FIRST (> 7% after fee):" if checks else "CHECK NEWS: none"); [print("  " + show(r)) for r in checks]
print(f"PROP paper-only (>= 4% after fee, not messaged): {len(propr)}"); [print("  " + show(r)) for r in propr[:5]]
print(f"paper rows to log: {len(paper)} (saved in paper.json)")
for n in notes: print("note: " + n)
