"""Edge scanner: Pinnacle (sharp price) vs Polymarket US + Kalshi (where Johnny bets). Alert only, never bets.
usage: python3 scan.py ODDSAPI_KEY ODDSPAPI_KEY [--dry] [--opfile=cached.json] [--schedfile=events.json] [--hi=HOURS] [--now=ISO]
  1. WINDOW   which games start 5-125 min from now (free Odds API event list; nothing in window -> "pulling: nothing")
  2. PINNACLE one OddsPapi request = every league's game lines + alternate lines + player props
              (backup if OddsPapi fails or is nearly out: The Odds API, game lines only, 3 credits per league)
  3. VERIFY   every OddsPapi game is checked against the Odds API's home/away; disagreement or no match = game rejected
  4. COMPARE  every exactly matching full-game line on Polymarket and Kalshi, after order-level fees on a $1 order
  5. SANITY   Pinnacle moneyline vs exchange mid; big gap = whole game quarantined (never messaged)
  6. PICK     best line per game per market; edges >= 7% are QUARANTINE (logged, never messaged)
  outputs: fair.json (every fair price + snapshot time), alerts.json, paper.json (Paper rows, 19 values), diag.json (Diagnostics rows, 14 values),
           diagnostics.json (full detail of rejects + quarantine)
Audit changes (Dec 19): home/away cross-check, period parsed from the path segment, .5 lines only, spread/total outcome
validation, stale-price check, no fuzzy Kalshi fallback, order-level fee rounding, CHECK replaced by QUARANTINE,
closing snapshots only 3-35 min before start with their own timestamp.
"""
import json, math, re, sys, time, unicodedata, urllib.request, urllib.error
from decimal import Decimal, ROUND_HALF_EVEN
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

# ============ SETTINGS ============
CT = ZoneInfo("America/Chicago")
OA, OP = "https://api.the-odds-api.com/v4", "https://api.oddspapi.io/v4"
PM, KA = "https://gateway.polymarket.us", "https://api.elections.kalshi.com/trade-api/v2"
#          Odds API key            OddsPapi id  Polymarket slug/sport    Kalshi prefix
LEAGUES = {"NFL": ("americanfootball_nfl", 31,    "nfl", "football",   "KXNFL"),
           "NBA": ("basketball_nba",       132,   "nba", "basketball", "KXNBA"),
           "NHL": ("icehockey_nhl",        234,   "nhl", "hockey",     "KXNHL"),
           "CBB": ("basketball_ncaab",     648,   "cbb", "basketball", "KXNCAAMB"),
           "CFB": ("americanfootball_ncaaf", 27625, "cfb", "football", "KXNCAAF")}
MN = {"Minnesota Vikings", "Minnesota Timberwolves", "Minnesota Wild", "Minnesota Twins"}
TAKE_MIN, POST_MIN = 0.02, 0.03     # unchanged betting thresholds: take the ask at >= 2% after fee; rest a limit at >= 3%
QUARANTINE_MIN = 0.07               # game-line edge this big = almost always bad data: logged for review, never messaged
PROP_MIN, PROP_QUARANTINE = 0.04, 0.15
ML_SANITY = 0.10                    # Pinnacle moneyline fair vs a two-sided exchange mid: bigger gap = whole game quarantined
FLIP_TOL = 0.04                     # ...and if (1 - fair) is within this of the mid, the reason says "looks like a team flip"
MAX_SPREAD_FOR_MID = 0.05           # only trust an exchange mid when bid/ask are this close
CLOSE_MIN, CLOSE_MAX = 3, 35        # closing snapshot = a fair price taken 3-35 min before start (every game gets one at :10/:40 scans)
PIN_STALE_MIN = 240                 # a Pinnacle price unchanged this long (minutes) is not used
ORIENT_TOL_MIN = 20                 # OddsPapi vs Odds API start times must agree within this many minutes
OP_RESERVE, OA_RESERVE = 3, 30
K_TAKER, K_MAKER = 0.07, 0.0175     # Kalshi fee coefficients (maker fee only in designated markets: charging it is conservative)
PM_TAKER_DEFAULT = 0.11             # Polymarket US retail Tier 1 (< $10k 30-day taker volume); maker: no fee, no rebate below $10M
STAKE = 1.0                         # $ per bet (fees are rounded per order, so the order size matters)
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

# ============ HELPERS (pure, unit-tested) ============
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
def devig(d1, d2):                 # decimal odds -> fair probabilities, Shin method; always sums to 1
    q1, q2 = 1 / d1, 1 / d2; S, lo, hi = q1 + q2, 0.0, 0.4
    sh = lambda q, z: ((z * z + 4 * (1 - z) * q * q / S) ** 0.5 - z) / (2 * (1 - z))
    z = 0.0
    for _ in range(60):
        z = (lo + hi) / 2
        if sh(q1, z) + sh(q2, z) > 1: lo = z
        else: hi = z
    a = sh(q1, z); return a, 1 - a
def devig_prop(d1, d2):            # proportional (multiplicative) vig removal, for comparison only
    q1, q2 = 1 / d1, 1 / d2; return q1 / (q1 + q2), q2 / (q1 + q2)
def am2dec(a): return 1 + (a / 100 if a > 0 else 100 / -a)
def half_line(x): return x is not None and abs(abs(float(x)) % 1 - 0.5) < 1e-9     # .5 lines only: no push, so YES/NO is a true 2-way
def qty(p): return max(1, int(STAKE / p + 1e-9))   # contracts a $1 order buys at price p
def kfee(p, th=K_TAKER):           # Kalshi fee per contract. Verified on Johnny's real fills (Dec 19): fee = 0.07 x C x P x (1-P) rounded
    return math.ceil(round(th * p * (1 - p) * 10000, 6)) / 10000   # up to $0.0001 (NOT the cent), and orders buy fractional contracts
def pmfee(p, th=PM_TAKER_DEFAULT): # Polymarket US fee per contract on a $1 order: nearest cent per order, banker's rounding
    c = qty(p); f = Decimal(repr(round(th * c * p * (1 - p), 10))).quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)
    return float(f) / c
def order_cost(p, fee_fn):         # gross price, quantity, fee and total cost of a $1 order, stored separately
    c = qty(p); fee = round(fee_fn(p) * c, 2); return dict(qty=c, gross=round(p * c, 2), fee=fee, total=round(p * c + fee, 2))

def orient(p1, p2, start, sched):
    """Check OddsPapi's team order against the Odds API event list (home_team/away_team).
    Returns ("ok"|"flipped"|"nomatch"|"ambiguous", event). OddsPapi's participant1 is NOT always the home team
    (Dec 19: Towson/George Mason and Kentucky/North Carolina were listed backwards), and the scanner reads Pinnacle's
    "home"/"away" prices onto participant1/participant2, so a backwards listing swaps the teams' prices."""
    n1, n2, hits = norm(p1), norm(p2), []
    for e in sched:
        if abs(ts(e["commence_time"]) - start) > timedelta(minutes=ORIENT_TOL_MIN): continue
        h, a = norm(e["home_team"]), norm(e["away_team"])
        if (n1, n2) == (h, a) or n1 == h or n2 == a: hits.append(("ok", e))
        elif (n1, n2) == (a, h) or n1 == a or n2 == h: hits.append(("flipped", e))
    if not hits: return "nomatch", None
    if len(hits) > 1: return "ambiguous", None
    return hits[0]

def parse_pinnacle_market(path, outcomes, now):
    """One OddsPapi Pinnacle market -> (kind, period, alt, px dict outcomeId->decimal, age_min) or (None, reason)."""
    seg = path.split("/"); kind = seg[-1]
    if kind not in ("moneyline", "spreads", "totals"): return None, "not a game line"
    if len(seg) < 3 or seg[-2] != "0": return None, "not full game"      # period segment: 0 = full game (1 = first half, ...)
    px, ages = {}, []
    for o in outcomes.values():
        for p in o.get("players", {}).values():
            if p.get("active", True) and (p.get("price") or 0) > 1:
                px[p["bookmakerOutcomeId"]] = p["price"]
                ch = p.get("bookmakerChangedAt") or p.get("changedAt")
                if ch: ages.append((now - ts(ch)).total_seconds() / 60)
    if len(px) != 2: return None, "not exactly 2 active prices"
    age = max(ages) if ages else None
    if age is not None and age > PIN_STALE_MIN: return None, f"stale Pinnacle price ({age:.0f} min unchanged)"
    return (kind, "0", not path.startswith("line/"), px, age), None

def pinnacle_sides(kind, px):
    """Validate outcome ids and return [(side, line, price), (side, line, price)] for (home/over, away/under) or raise ValueError."""
    if kind == "moneyline":
        if set(px) != {"home", "away"}: raise ValueError(f"moneyline outcome ids {sorted(px)}")
        return [("home", None, px["home"]), ("away", None, px["away"])]
    parsed = {}
    for oid, d in px.items():
        x, s = oid.split("/")               # spreads "-1.0/home" + "-1.0/away" (both carry the HOME line); totals "154.0/over" + "154.0/under"
        parsed[s] = (float(x), d)
    want = {"home", "away"} if kind == "spreads" else {"over", "under"}
    if set(parsed) != want: raise ValueError(f"{kind} outcome sides {sorted(parsed)}")
    (xa, _), (xb, _) = parsed.values()
    if abs(xa - xb) > 1e-9: raise ValueError(f"{kind} outcomes carry different lines {xa} vs {xb}")
    if kind == "spreads":
        hx = parsed["home"][0]; return [("home", hx, parsed["home"][1]), ("away", -hx, parsed["away"][1])]
    x = parsed["over"][0]; return [("over", x, parsed["over"][1]), ("under", x, parsed["under"][1])]

def sanity_check(ml_rows):
    """ml_rows: moneyline rows of one game (any venue). Returns a quarantine reason or None.
    Uses only two-sided books (ask - bid <= MAX_SPREAD_FOR_MID)."""
    for r in ml_rows:
        if r["ask"] - r["bid"] > MAX_SPREAD_FOR_MID or r["bid"] <= 0: continue
        mid = (r["ask"] + r["bid"]) / 2; gap = r["fair"] - mid
        if abs(gap) > ML_SANITY:
            flip = abs((1 - r["fair"]) - mid) <= FLIP_TOL
            return (f"Pinnacle moneyline {r['fair']:.1%} for {r['side']} vs {r['venue']} mid {mid:.1%}"
                    + (" - looks like a home/away team flip" if flip else ""))
    return None

def orientation_vote(ml_rows):
    """For a game whose team order isn't confirmed by the Odds API: does the exchange moneyline agree with Pinnacle's
    team assignment? "confirmed" if every two-sided book is closer to fair than to (1 - fair) and at least one exists;
    "contradicted" if any is closer to (1 - fair); "unverifiable" otherwise. A near-50/50 game can't be confirmed
    (fair and 1 - fair are too close), which is exactly where a flip hides as a small, believable edge (UNC/Kentucky)."""
    seen = False
    for r in ml_rows:
        if r["ask"] - r["bid"] > MAX_SPREAD_FOR_MID or r["bid"] <= 0: continue
        mid = (r["ask"] + r["bid"]) / 2; d_ok, d_flip = abs(r["fair"] - mid), abs((1 - r["fair"]) - mid)
        if d_flip <= d_ok: return "contradicted"
        if d_flip - d_ok < 0.10: return "unverifiable"           # fair within ~5 pts of 50%: a flip would look like a small edge
        seen = True
    return "confirmed" if seen else "unverifiable"

def classify(r):
    """Row -> alert type. Thresholds unchanged; anything at or above QUARANTINE_MIN goes to review instead of to Johnny."""
    if r["prop"]:
        if r["take"] >= PROP_QUARANTINE: return "QUARANTINE"
        return "PROP" if r["take"] >= PROP_MIN else None
    if max(r["take"], r["post"]) >= QUARANTINE_MIN: return "QUARANTINE"
    if r["take"] >= TAKE_MIN: return "TAKE"
    if r["post"] >= POST_MIN: return "POST"
    return None

def post_price(fair, bid, ask, post_fee_fn):
    """Resting limit: one tick above the bid, but never a price that leaves < 3% edge; must stay below the ask."""
    px = round(bid + 0.01, 2)
    if fair - px - post_fee_fn(px) < POST_MIN: px = int((fair - POST_MIN) * 100 + 1e-9) / 100
    if not (bid <= px < ask) or px <= 0: return px, -1
    return px, fair - px - post_fee_fn(px)

def closing_entries(fairs, now):
    """Closing snapshots: fair prices taken 3-35 min before start, each with its own timestamp."""
    return [f for f in fairs if CLOSE_MIN <= f["min_before"] <= CLOSE_MAX]

def pm_team(s, g):                 # Polymarket market side -> g's home/away team name, or None
    t = s.get("team") or {}; nm, al = norm(t.get("name", "")), norm(t.get("alias") or "")
    if not nm: return None
    hits = []
    for full in (g["home"], g["away"]):
        o = norm(full)
        if o == nm or o == f"{nm} {al}".strip() or (al and o.endswith(" " + al) and o.split()[0] == nm.split()[0]) \
           or (len(nm.split()) > 1 and o.split()[0] == nm.split()[0] and o.split()[-1] == nm.split()[-1]): hits.append(full)
    if not hits and g["lg"] in ("NBA", "NHL", "NFL"):      # pro nickname, e.g. "Timberwolves"
        hits = [full for full in (g["home"], g["away"]) if norm(full).split()[-1] in (nm.split()[-1], al.split()[-1] if al else "")]
    return hits[0] if len(hits) == 1 else None
def kname(kn, g):                  # Kalshi short team name ("San Antonio", "Los Angeles L", "Youngstown St.") -> g's home/away name, or None
    n, hits = norm(kn).replace(" state", " st"), []
    for full in (g["home"], g["away"]):
        t, w = norm(full).replace(" state", " st"), n.split()
        if len(w) > 1 and len(w[-1]) == 1:
            c = " ".join(w[:-1])
            if t.startswith(c + " ") and t[len(c) + 1:].startswith(w[-1]): hits.append(full)
        elif t == n or (t.startswith(n + " ") and t[len(n) + 1:].split()[0] != "st"): hits.append(full)
    return hits[0] if len(hits) == 1 else None
def kalshi_sides(kind, code, x, names, other):
    """Kalshi market -> [(pinnacle key, label, "Yes"|"No")]. YES on 'T wins by over x' = T -x; NO = other team +x."""
    if kind == "h2h":
        t = names.get(code)
        if not t: return []
        return [((kind, norm(t), None), t, "Yes"), ((kind, norm(other[t]), None), other[t], "No")]
    if not half_line(x): return []
    if kind == "spreads":
        t = names.get(code.rstrip("0123456789"))
        if not t: return []
        return [((kind, norm(t), -x), f"{t} {-x:+g}", "Yes"), ((kind, norm(other[t]), x), f"{other[t]} {x:+g}", "No")]
    return [((kind, "over", x), f"Over {x:g}", "Yes"), ((kind, "under", x), f"Under {x:g}", "No")]
def polymarket_side_key(kind, s, line, team):
    """Polymarket side -> (pinnacle key, label). The market's line is from the LONG side's team; the short side gets -line."""
    if kind == "totals": return ("totals", norm(s["description"]), line), f"{s['description']} {line:g}"
    if kind == "h2h": return (kind, norm(team), None), team
    sl = line if s["long"] else -line
    return (kind, norm(team), sl), f"{team} {sl:+g}"

# ============ MAIN ============
def main(argv):
    OA_KEY, OP_KEY, ARGS = argv[0], argv[1], argv[2:]
    DRY = "--dry" in ARGS
    opt = lambda k: next((a[len(k) + 3:] for a in ARGS if a.startswith(f"--{k}=")), None)
    OPFILE, SCHEDFILE, HI_H, NOW = opt("opfile"), opt("schedfile"), opt("hi"), opt("now")
    now = ts(NOW) if NOW else datetime.now(timezone.utc); nct = now.astimezone(CT); run_id = now.strftime("%Y%m%dT%H%M%SZ")
    first_run = nct.hour == (10 if nct.weekday() >= 5 or nct.day == 25 else 14)
    alert_from = now + timedelta(minutes=5 if first_run else 65)
    lo, hi = now + timedelta(minutes=5), now + timedelta(minutes=125)
    if HI_H: hi = now + timedelta(hours=float(HI_H))
    # ---------- 1. WINDOW ----------
    if SCHEDFILE: ALLEV, oa_left = json.load(open(SCHEDFILE)), 999
    else:
        _, h = get(f"{OA}/sports/?apiKey={OA_KEY}"); oa_left = int(h.get("x-requests-remaining"))
        ALLEV = {lg: get(f"{OA}/sports/{v[0]}/events?apiKey={OA_KEY}")[0] for lg, v in LEAGUES.items()}
    SCHED = {lg: [e for e in evs if lo <= ts(e["commence_time"]) <= hi] for lg, evs in ALLEV.items()}
    SCHED = {lg: g for lg, g in SCHED.items() if g}
    print(f"window {lo.astimezone(CT):%a %-I:%M %p}-{hi.astimezone(CT):%-I:%M %p} CT | Odds API credits {oa_left}")
    print("pulling: " + (", ".join(f"{lg} {len(g)}" for lg, g in SCHED.items()) if SCHED else "nothing"))
    if DRY or not SCHED: return
    # ---------- 2. PINNACLE ----------
    notes, fairs, GAMES, rejects = [], [], [], []
    def reject(game, lg, reason, **kw): rejects.append(dict(run=run_id, game=game, league=lg, reason=reason, **kw))
    def add_line(g, kind, a, b, alt, age):
        fa, fb = devig(a[2], b[2]); pa, pb = devig_prop(a[2], b[2])
        for (side, line, _), f, fp in ((a, fa, pa), (b, fb, pb)):
            k = (kind, norm(side), line)
            if alt and k in g["lines"] and not g["lines"][k]["alt"]: continue     # main line wins over an alt copy
            g["lines"][k] = dict(fair=f, fair_prop=fp, alt=alt, age=age)
    def from_oddspapi(raw):
        lg_of = {v[1]: lg for lg, v in LEAGUES.items()}
        for f in raw:
            b, lg = (f.get("bookmakerOdds") or {}).get("pinnacle"), lg_of.get(f.get("tournamentId"))
            if not lg or f.get("statusId") != 0 or not b or not b.get("bookmakerIsActive") or b.get("suspended"): continue
            P1, P2, start = f["participant1Name"], f["participant2Name"], ts(f["startTime"])
            if not (lo <= start <= hi): continue
            st, ev = orient(P1, P2, start, ALLEV.get(lg, []))
            H, A = P1, P2              # Pinnacle "home"/"away" prices are read onto participant1/participant2
            g = dict(lg=lg, home=H, away=A, start=start, lines={}, props={}, orient=st,
                     orient_note={"ok": "", "flipped": f"OddsPapi lists {P1} first but Odds API home is {ev['home_team'] if ev else '?'}",
                                  "nomatch": "no Odds API game to cross-check home/away", "ambiguous": "more than one Odds API game could match"}[st],
                     pin_id=(f.get("externalProviders") or {}).get("pinnacleId"), fixture=f.get("fixtureId"))
            for mid, m in b.get("markets", {}).items():
                if not m.get("marketActive", True): continue
                path = m.get("bookmakerMarketId", "")
                if path.rsplit("/", 1)[-1] in ("moneyline", "spreads", "totals"):
                    res, why = parse_pinnacle_market(path, m["outcomes"], now)
                    if not res: continue
                    kind, _, alt, px, age = res
                    try: (s1, x1, d1), (s2, x2, d2) = pinnacle_sides(kind, px)
                    except ValueError as ex: reject(f"{A} @ {H}", lg, f"Pinnacle {kind} outcomes invalid: {ex}"); continue
                    if kind != "moneyline" and not half_line(x1): continue    # integer lines can push: no exact exchange equivalent
                    if kind == "moneyline": add_line(g, "h2h", (H, None, d1), (A, None, d2), alt, age)
                    elif kind == "spreads": add_line(g, "spreads", (H, x1, d1), (A, x2, d2), alt, age)
                    else: add_line(g, "totals", ("Over", x1, d1), ("Under", x2, d2), alt, age)
                elif mid.isdigit() and int(mid) in PROP_OF_ID:
                    stat, line = PROP_OF_ID[int(mid)]; by = {}
                    for oid, o in m["outcomes"].items():
                        for p in o["players"].values():
                            if p.get("playerName") and p.get("active", True) and (p.get("price") or 0) > 1:
                                by.setdefault(p["playerName"], {})["over" if int(oid) == int(mid) else "under"] = p["price"]
                    for name, s in by.items():
                        if len(s) == 2: g["props"][(person(name), stat, line)] = (devig(s["over"], s["under"])[0], display(name))
            GAMES.append(g)
    def from_oddsapi(lg):              # backup: game lines only, 3 credits per league (Odds API gives real home/away)
        games, _ = get(f"{OA}/sports/{LEAGUES[lg][0]}/odds/?apiKey={OA_KEY}&bookmakers=pinnacle&markets=h2h,spreads,totals&oddsFormat=american")
        for e in games:
            bk = [b for b in e.get("bookmakers", []) if b["key"] == "pinnacle"]
            if not bk or not (lo <= ts(e["commence_time"]) <= hi): continue
            g = dict(lg=lg, home=e["home_team"], away=e["away_team"], start=ts(e["commence_time"]), lines={}, props={})
            for m in bk[0]["markets"]:
                age = (now - ts(m["last_update"])).total_seconds() / 60
                if len(m["outcomes"]) == 2 and age < 20:
                    a, b = m["outcomes"]
                    if m["key"] != "h2h" and not half_line(a.get("point")): continue
                    add_line(g, m["key"], (a["name"], a.get("point"), am2dec(a["price"])), (b["name"], b.get("point"), am2dec(b["price"])), False, age)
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
    snap_ct = nct.strftime("%Y-%m-%d %H:%M")
    for g in GAMES:
        gm, mb = f"{g['away']} @ {g['home']}", (g["start"] - now).total_seconds() / 60
        for (kind, side, line), L in g["lines"].items():
            nm = g["home"] if side == norm(g["home"]) else g["away"] if side == norm(g["away"]) else side.capitalize()
            label = nm if kind == "h2h" else f"{nm} {line:+g}" if kind == "spreads" else f"{nm} {line:g}"
            fairs.append(dict(league=g["lg"], market=kind + (" (alt)" if L["alt"] else ""), side=label, game=gm, start_ct=g["start"].astimezone(CT).isoformat(),
                              fair=round(L["fair"], 4), fair_prop=round(L["fair_prop"], 4), pin_age_min=None if L["age"] is None else round(L["age"]),
                              snap_ct=snap_ct, run=run_id, min_before=round(mb, 1), closing=CLOSE_MIN <= mb <= CLOSE_MAX))
        for (p, stat, line), (f, name) in g["props"].items():
            for ou, ff in (("Over", f), ("Under", 1 - f)):
                fairs.append(dict(league=g["lg"], market="prop", side=f"{name} {ou} {line:g} {stat}", game=gm, start_ct=g["start"].astimezone(CT).isoformat(),
                                  fair=round(ff, 4), fair_prop=None, pin_age_min=None, snap_ct=snap_ct, run=run_id, min_before=round(mb, 1), closing=CLOSE_MIN <= mb <= CLOSE_MAX))
    print(f"sharp source: {source}" + (f" ({op_left} OddsPapi requests left)" if op_left is not None else "")
          + f" | {len(GAMES)} games ({sum(g['orient'] != 'ok' for g in GAMES)} with unconfirmed team order: exchange check required)"
          + f" | {sum(len(g['lines']) for g in GAMES)} line sides, {sum(len(g['props']) for g in GAMES)} prop lines")
    # ---------- 3. COMPARE ----------
    rows = []
    def add_row(g, venue, kind, label, L, buy, bid, fee_fn, post_fee_fn, slug, long, prop=False, depth=None, contract=None, group=None):
        if not (0 < buy < 1): return
        fair = L if prop else L["fair"]
        take = fair - buy - fee_fn(buy)
        mx = max([c / 100 for c in range(1, 100) if fair - c / 100 - fee_fn(c / 100) >= TAKE_MIN], default=None)
        ppx, post = post_price(fair, bid, buy, post_fee_fn) if not prop else (None, -1)
        oc = order_cost(buy, fee_fn)
        rows.append(dict(lg=g["lg"], game=f"{g['away']} @ {g['home']}", start=f"{g['start'].astimezone(CT):%a %-I:%M %p} CT",
                         mn=bool(MN & {g["home"], g["away"]}), late=g["start"] < alert_from, kind=kind + (" (alt)" if not prop and L["alt"] else ""), base=kind,
                         side=label, venue=venue, slug=slug, long=long, fair=round(fair, 4), ask=buy, bid=bid, fee=round(fee_fn(buy), 4), take=round(take, 4),
                         max=mx, post_px=ppx, post=round(post, 4), prop=prop, depth_usd=depth, contract=contract, cost=oc,
                         pin_age=None if prop or L["age"] is None else round(L["age"]),
                         group=(f"{g['away']} @ {g['home']}", group or kind)))
    for lg in SCHED:                   # --- Polymarket ---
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
            evs = [e for e in pev if abs(ts(e["startTime"]) - g["start"]) <= timedelta(hours=3)
                   and {g["home"], g["away"]} <= {pm_team(s, g) for m in e.get("markets", []) for s in m.get("marketSides", []) if s.get("team")}]
            if len(evs) != 1:
                notes.append(f"{'no' if not evs else 'ambiguous'} Polymarket match: {g['away']} @ {g['home']}"); continue
            try: markets = get(f"{PM}/v1/events/slug/{evs[0]['slug']}")[0]["event"]["markets"]
            except Exception as ex: notes.append(f"Polymarket event failed {evs[0]['slug']}: {ex}"); continue
            for m in markets:
                smt = m.get("sportsMarketType", "")
                if not m.get("active") or m.get("closed"): continue
                try: bid, ask = float(m["bestBidQuote"]["value"]), float(m["bestAskQuote"]["value"])
                except Exception: continue
                if not (0 < bid < ask < 1): continue
                th = float(m.get("feeCoefficient") or PM_TAKER_DEFAULT); fee = lambda p, th=th: pmfee(p, th); line = m.get("line")
                kind = {f"{sport}_team_full_game_winner": "h2h", f"{sport}_team_full_game_total": "totals", f"{sport}_team_full_game_spread": "spreads"}.get(smt)
                if kind:
                    sides = m.get("marketSides", [])
                    if len(sides) != 2 or sum(bool(s.get("long")) for s in sides) != 1: continue
                    if kind == "totals":
                        if {norm(s.get("description", "")) for s in sides} != {"over", "under"} or not half_line(line): continue
                        teams = [None, None]
                    else:
                        teams = [pm_team(s, g) for s in sides]
                        if None in teams or teams[0] == teams[1]:
                            reject(f"{g['away']} @ {g['home']}", lg, f"Polymarket {kind} sides do not map to two different teams", slug=m["slug"]); continue
                        if kind == "spreads" and not half_line(line): continue
                    for s, team in zip(sides, teams):
                        lng = bool(s["long"]); buy, bbid = (ask, bid) if lng else (round(1 - bid, 4), round(1 - ask, 4))
                        key, label = polymarket_side_key(kind, s, line, team)
                        if key in g["lines"]: add_row(g, "Polymarket", kind, label, g["lines"][key], buy, bbid, fee, lambda p: 0, m["slug"], lng)
                stat = PM_PROP.get(smt)        # player prop: "Will X record at least N ..." = Over N-0.5 (YES) / Under (NO)
                q = re.match(r"Will (.+?) (?:record|throw) (?:at least )?(\d+)", m.get("question") or "")
                if stat and q and line is not None:
                    k = (person(q.group(1)), stat, float(line) - 0.5)
                    if k in g["props"]:
                        f, name = g["props"][k]
                        add_row(g, "Polymarket", "prop", f"{name} Over {k[2]:g} {stat}", f, ask, bid, fee, fee, m["slug"], True, prop=True, group=f"{name} {stat}")
                        add_row(g, "Polymarket", "prop", f"{name} Under {k[2]:g} {stat}", 1 - f, round(1 - bid, 4), round(1 - ask, 4), fee, fee, m["slug"], False, prop=True, group=f"{name} {stat}")
    def kevents(series):
        out, cur = [], ""
        for _ in range(8):
            d = get(f"{KA}/events?series_ticker={series}&status=open&with_nested_markets=true&limit=200" + (f"&cursor={cur}" if cur else ""))[0]
            out += d.get("events", []); cur = d.get("cursor")
            if not cur: break
        return out
    def kbook(m, side):
        p = side.lower()
        try: buy, bid = float(m[f"{p}_ask_dollars"]), float(m[f"{p}_bid_dollars"])
        except Exception: return None
        try: dep = round(float(m["yes_ask_size_fp" if side == "Yes" else "yes_bid_size_fp"]) * buy)
        except Exception: dep = None
        return buy, bid, dep
    for lg in SCHED:                   # --- Kalshi ---
        gs = [g for g in GAMES if g["lg"] == lg]
        if not gs: continue
        pre = LEAGUES[lg][4]
        try:
            kg = kevents(pre + "GAME"); ks = {e["event_ticker"].split("-", 1)[1]: e for e in kevents(pre + "SPREAD")}
            kt = {e["event_ticker"].split("-", 1)[1]: e for e in kevents(pre + "TOTAL")}
        except Exception as ex: notes.append(f"Kalshi {lg} list failed: {ex}"); kg = []
        for g in gs:
            hits = []
            for e in kg:
                ms = e.get("markets", [])
                if len(ms) != 2 or not timedelta(0) <= ts(ms[0]["expected_expiration_time"]) - g["start"] <= timedelta(hours=6): continue
                names = {m["ticker"].rsplit("-", 1)[1]: kname(m["yes_sub_title"], g) for m in ms}
                if None not in names.values() and set(names.values()) == {g["home"], g["away"]}:   # both names must match exactly-ish; no word-overlap fallback
                    suf = e["event_ticker"].split("-", 1)[1]; hits.append((names, e, ks.get(suf), kt.get(suf)))
            if len(hits) != 1: notes.append(f"{'no' if not hits else 'ambiguous'} Kalshi match: {g['away']} @ {g['home']}"); continue
            names, ge, se, te = hits[0]; other = {g["home"]: g["away"], g["away"]: g["home"]}
            for kind, e in (("h2h", ge), ("spreads", se), ("totals", te)):
                if kind == "h2h" and lg == "NFL": continue             # Kalshi NO wins on a tie; Pinnacle's 2-way moneyline refunds it
                for m in (e or {}).get("markets", []):
                    if m.get("status") != "active": continue
                    for key, label, side in kalshi_sides(kind, m["ticker"].rsplit("-", 1)[1], m.get("floor_strike"), names, other):
                        bk = kbook(m, side)
                        if key in g["lines"] and bk:
                            add_row(g, "Kalshi", kind, label, g["lines"][key], bk[0], bk[1], kfee, lambda p: kfee(p, K_MAKER), m["ticker"], side == "Yes",
                                    depth=bk[2], contract=f"{side.upper()} on '{m.get('title') or m.get('yes_sub_title')}'")
        props = {k: (g, v) for g in gs for k, v in g["props"].items()}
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
    # ---------- 4. SANITY + PICK ----------
    bad_games = {}
    for g in GAMES:
        gm = f"{g['away']} @ {g['home']}"; ml = [r for r in rows if r["game"] == gm and r["base"] == "h2h"]
        why = sanity_check(ml)
        if not why and g.get("orient", "ok") != "ok":    # team order not confirmed by the Odds API: the exchanges must confirm it
            v = orientation_vote(ml)
            if v != "confirmed": why = f"{g['orient_note']}; exchange moneyline {'points the other way (team flip?)' if v == 'contradicted' else 'cannot confirm it'}"
            else: notes.append(f"team order checked against exchange moneyline and confirmed: {gm} ({g['orient_note']})")
        if why:
            bad_games[gm] = why
            reject(gm, g["lg"], "game quarantined: " + why, pinnacle_id=g.get("pin_id"), fixture=g.get("fixture"),
                   ml=[dict(venue=r["venue"], side=r["side"], fair=r["fair"], bid=r["bid"], ask=r["ask"]) for r in ml])
    groups = {"TAKE": [], "POST": [], "PROP": [], "QUARANTINE": []}
    for r in rows:
        t = "QUARANTINE" if r["game"] in bad_games and (r["take"] >= TAKE_MIN or r["post"] >= POST_MIN) else classify(r)
        if t: r["type"] = t; r["why"] = bad_games.get(r["game"]) or (f"edge {max(r['take'], r['post']):+.1%} >= {QUARANTINE_MIN:.0%}" if t == "QUARANTINE" else ""); groups[t].append(r)
    seen = set()
    for t in ("QUARANTINE", "TAKE", "POST", "PROP"):
        best = {}
        for r in groups[t]:
            k = r["group"]
            if k not in seen and (k not in best or (r["take"], r["post"]) > (best[k]["take"], best[k]["post"])): best[k] = r
        seen |= set(best); groups[t] = sorted(best.values(), key=lambda r: (not r["mn"], -r["take"], -r["post"]))
    for r in groups["TAKE"] + groups["POST"] + groups["PROP"]:
        if r["venue"] == "Polymarket":
            try:
                b = get(f"{PM}/v1/markets/{r['slug']}/book")[0]["marketData"]; lvl = (b.get("offers") if r["long"] else b.get("bids")) or []
                r["depth_usd"] = round(float(lvl[0]["qty"]) * r["ask"]) if lvl else 0
            except Exception: pass
    json.dump(fairs, open("fair.json", "w"), indent=1)
    json.dump({"take": groups["TAKE"], "post": groups["POST"], "prop": groups["PROP"], "quarantine": groups["QUARANTINE"]}, open("alerts.json", "w"), indent=1, default=str)
    json.dump({"rejects": rejects, "quarantine": groups["QUARANTINE"], "notes": notes}, open("diagnostics.json", "w"), indent=1, default=str)
    def prow(t, r):
        oc = r["cost"] if t != "POST" else order_cost(r["post_px"], lambda p: 0)
        return [snap_ct, r["game"], r["start"], r["lg"], r["kind"], r["side"], ("LATE " if r["late"] else "") + t,
                r["post_px"] if t == "POST" else round(r["ask"] + r["fee"], 4), r["fair"], r["slug"], "Yes" if r["long"] else "No", r["depth_usd"], r["venue"],
                run_id, oc["gross"], oc["qty"], oc["fee"], oc["total"], r["pin_age"]]
    paper = [prow(t, r) for t in ("TAKE", "POST", "PROP") for r in groups[t]]
    json.dump(paper, open("paper.json", "w"))
    # Diagnostics sheet rows (never in Paper, never messaged): Logged, Game, Start, League, Market, Side, Venue, Kind, Fair, Price, Edge, Reason, Slug, Run
    diag = [[snap_ct, r["game"], r["start"], r["lg"], r["kind"], r["side"], r["venue"], "QUARANTINE", r["fair"],
             r["post_px"] if r["post"] > r["take"] else round(r["ask"] + r["fee"], 4), round(max(r["take"], r["post"]), 4), r["why"], r["slug"], run_id]
            for r in groups["QUARANTINE"]]
    qg = {r["game"] for r in groups["QUARANTINE"]}
    diag += [[snap_ct, x["game"], "", x["league"], "", "", "", "REJECT", None, None, None, x["reason"], x.get("slug", ""), run_id]
             for x in rejects if x["game"] not in qg or not x["reason"].startswith("game quarantined")]
    json.dump(diag, open("diag.json", "w"))
    def show(r):
        s = f"{r['venue']}{' [buy ' + r['contract'] + ']' if r.get('contract') else ''} | {'LATE ' if r['late'] else ''}{'MN ' if r['mn'] else ''}{r['lg']} {r['kind']} | {r['side']} | {r['game']}, {r['start']} | fair {r['fair']:.1%}"
        if r.get("type") == "POST": return s + f" | POST limit {r['post_px']*100:.0f}c (edge {r['post']:+.1%}; ask now {r['ask']*100:.0f}c)"
        return s + f" | TAKE at {r['ask']*100:.0f}c (max {(r['max'] or 0)*100:.0f}c), fee {r['fee']*100:.1f}c, edge after fee {r['take']:+.1%}, ${r['depth_usd']} at that price"
    print(f"compared: {sum(not r['prop'] for r in rows)} game-line sides + {sum(r['prop'] for r in rows)} prop sides in {len({r['game'] for r in rows})} games "
          f"({sum(r['venue'] == 'Kalshi' for r in rows)} Kalshi)")
    print("TAKE (>= 2% after fee):" if groups["TAKE"] else "TAKE: none"); [print("  " + show(r)) for r in groups["TAKE"]]
    posts = groups["POST"]
    print("POST (resting limit, >= 3%):" if posts else "POST: none"); [print("  " + show(r)) for r in [x for x in posts if x["mn"]] + [x for x in posts if not x["mn"]][:5]]
    print(f"QUARANTINE (logged for review, never messaged): {len(groups['QUARANTINE'])}"); [print("  " + show(r) + f" | WHY: {r['why']}") for r in groups["QUARANTINE"]]
    print(f"PROP paper-only (not messaged): {len(groups['PROP'])}")
    print(f"rejected (diagnostics.json): {len(rejects)}"); [print(f"  {x['league']} {x['game']}: {x['reason']}") for x in rejects[:15]]
    print(f"paper rows to log: {len(paper)} (saved in paper.json) | diagnostics rows: {len(diag)} (saved in diag.json)")
    for n in notes: print("note: " + n)

if __name__ == "__main__":
    main(sys.argv[1:])
