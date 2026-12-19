import json, urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo
# usage: python3 fills.py  (Polymarket + Kalshi; reads posts.json = [[sheet_row, slug, "Yes"|"No", cost, "YYYY-MM-DD HH:MM" logged CT, game start ISO], ...]); free
# A resting limit buy probably filled if the market traded at or through its price AFTER it was posted and BEFORE the game started.
# Only meaningful before tip-off: after the start, in-game swings overwrite the price extremes.
CT = ZoneInfo("America/Chicago")
def t(x):
    x = x.rstrip("Z"); base, _, frac = x.partition(".")
    return datetime.fromisoformat(base + ("." + frac[:6] if frac else "") + "+00:00")
for row, slug, side, cost, logged, start in json.load(open("posts.json")):
    try:
        posted = datetime.strptime(str(logged)[:16].replace("T", " "), "%Y-%m-%d %H:%M").replace(tzinfo=CT)
        if slug.startswith("KX"):                                                          # Kalshi: any trade at/through our price between posting and start?
            u = f"https://api.elections.kalshi.com/trade-api/v2/markets/trades?ticker={slug}&min_ts={int(posted.timestamp())}&max_ts={int(datetime.fromisoformat(start).timestamp())}&limit=1000"
            tr = json.load(urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "edge-scanner"}), timeout=20)).get("trades", [])
            k = "yes_price_dollars" if side == "Yes" else "no_price_dollars"
            print(row, "filled" if any(float(x[k]) <= float(cost) + 1e-9 for x in tr) else "nofill"); continue
        req = urllib.request.Request(f"https://gateway.polymarket.us/v1/markets/{slug}/book", headers={"User-Agent": "edge-scanner"})
        st = json.load(urllib.request.urlopen(req, timeout=20))["marketData"]["stats"]
        if side == "Yes": px, at = float(st["lowPx"]["value"]), st["lowSetTime"]            # buying Yes fills when Yes trades down to cost
        else: px, at = 1 - float(st["highPx"]["value"]), st["highSetTime"]                 # buying No fills when Yes trades up to 1 - cost
        if t(at) >= datetime.fromisoformat(start): res = "unknown"                          # extreme set in-game: can't tell
        elif px > float(cost) + 1e-9: res = "nofill"                                       # never traded at our price
        elif t(at) >= posted: res = "filled"                                               # traded at our price after we posted
        else: res = "unknown"                                                              # extreme was set before we posted
    except Exception:
        res = "unknown"
    print(row, res)
