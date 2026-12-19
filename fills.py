"""POST fill check from PUBLIC data (Polymarket US + Kalshi). Free. Run BEFORE the game starts.
usage: python3 fills.py   (reads posts.json = [[sheet_row, slug_or_ticker, "Yes"|"No", limit_price, "YYYY-MM-DD HH:MM" logged CT, game start ISO], ...])
prints one line per order: row STATUS detail
Public trade data can PROVE a resting buy did NOT fill (nobody traded at or through its price on its side of the book).
It can never prove it DID fill: a trade at our price may have hit someone ahead of us in the queue. So the only statuses
this script gives are:
  CONFIRMED_NO_FILL  no qualifying trade at or through the limit between posting and the check
  UNKNOWN            a qualifying trade happened (detail says touched vs traded through) or the data can't tell
CONFIRMED_FILLED and PARTIAL_FILL come only from Johnny's order confirmations (Bets sheet: filled qty, fill price, fee)
or from authenticated order history (not set up; see the audit report).
"""
import json, sys, time, urllib.request, urllib.error
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
CT = ZoneInfo("America/Chicago")
KA, PM = "https://api.elections.kalshi.com/trade-api/v2", "https://gateway.polymarket.us"
EPS = 1e-9

def get(u):
    for i in range(4):
        try: return json.load(urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "edge-scanner"}), timeout=20))
        except urllib.error.HTTPError as e:
            if e.code != 429 or i == 3: raise
            time.sleep(2 * (i + 1))
def ts(x): return datetime.fromisoformat(x.replace("Z", "+00:00"))

def kalshi_status(trades, side, limit):
    """trades: Kalshi public trades between posting and the check. A resting buy of YES at p fills only when a taker SELLS
    YES, i.e. taker_side == "no", at yes_price <= p. A resting buy of NO at p fills only when taker_side == "yes" at no_price <= p."""
    want, k = ("no", "yes_price_dollars") if side == "Yes" else ("yes", "no_price_dollars")
    q = [t for t in trades if t.get("taker_side") == want and float(t[k]) <= limit + EPS]
    if not q: return "CONFIRMED_NO_FILL", "no trade hit bids at or below the limit"
    through = [t for t in q if float(t[k]) < limit - EPS]
    vol = sum(float(t.get("count_fp") or t.get("count") or 0) for t in q)
    return "UNKNOWN", (f"traded THROUGH the limit ({len(through)} trades below it): very likely filled, confirm in Kalshi" if through
                       else f"touched the limit ({len(q)} trades, {vol:.0f} contracts at exactly it): may or may not have filled")

def kalshi_trades(ticker, t0, t1):
    out, cur = [], ""
    for _ in range(20):                                # paginate: the old version stopped at 1000 trades
        d = get(f"{KA}/markets/trades?ticker={ticker}&min_ts={int(t0.timestamp())}&max_ts={int(t1.timestamp())}&limit=1000" + (f"&cursor={cur}" if cur else ""))
        out += d.get("trades", []); cur = d.get("cursor")
        if not cur: break
    return out

def polymarket_status(stats, side, limit, posted, start, now):
    """Polymarket US public data has only the session high/low (+ when set), no trade list. A resting buy of YES fills
    only if YES traded down to the limit; a NO buy only if YES traded up to 1 - limit."""
    if now >= start: return "UNKNOWN", "checked after the start: in-game prices overwrite the extremes"
    if side == "Yes": px, at = float(stats["lowPx"]["value"]), ts(stats["lowSetTime"])
    else: px, at = 1 - float(stats["highPx"]["value"]), ts(stats["highSetTime"])
    if px > limit + EPS:
        if posted.astimezone(CT).date() != now.astimezone(CT).date(): return "UNKNOWN", "posted on an earlier day: session extremes may have reset"
        return "CONFIRMED_NO_FILL", f"best price reached this session {px:.2f} never got to the limit {limit:.2f}"
    if at < posted: return "UNKNOWN", "the extreme was set before the order was posted"
    return "UNKNOWN", f"price reached {px:.2f} at or through the limit {limit:.2f} after posting: may have filled, confirm in Polymarket"

def check(row, slug, side, limit, logged, start, now=None):
    now = now or datetime.now(timezone.utc)
    posted = datetime.strptime(str(logged)[:16].replace("T", " "), "%Y-%m-%d %H:%M").replace(tzinfo=CT)
    st = datetime.fromisoformat(start)
    if slug.startswith("KX"):
        return kalshi_status(kalshi_trades(slug, posted, min(st, now)), side, float(limit))
    stats = get(f"{PM}/v1/markets/{slug}/book")["marketData"]["stats"]
    return polymarket_status(stats, side, float(limit), posted, st, now)

if __name__ == "__main__":
    for row, slug, side, limit, logged, start in json.load(open(sys.argv[1] if len(sys.argv) > 1 else "posts.json")):
        try: status, why = check(row, slug, side, limit, logged, start)
        except Exception as ex: status, why = "UNKNOWN", f"data error: {ex}"
        print(row, status, why)
