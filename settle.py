import json, sys, urllib.request
# usage: python3 settle.py  (reads pending.json = [[sheet_row, slug, "Yes"|"No"], ...]); free Polymarket + Kalshi calls
def get(u): return json.load(urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "edge-scanner"}), timeout=20))
for row, slug, side in json.load(open("pending.json")):
    try:
        if slug.startswith("KX"):      # Kalshi market ticker
            m = get(f"https://api.elections.kalshi.com/trade-api/v2/markets/{slug}")["market"]
            r = m.get("result")
            res = "open" if r not in ("yes", "no") else ("Win" if (r == "yes") == (side == "Yes") else "Loss")
        else:
            s = float(get(f"https://gateway.polymarket.us/v1/markets/{slug}/settlement")["settlement"])
            res = "Push" if 0 < s < 1 else ("Win" if (s == 1) == (side == "Yes") else "Loss")
    except Exception:
        res = "open"
    print(row, res)
