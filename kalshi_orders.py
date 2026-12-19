"""Johnny's own Kalshi orders + fills (READ-ONLY key). Never places, changes or cancels orders: it only calls GET endpoints.
usage: KALSHI_KEY_ID=... KALSHI_PRIVATE_KEY="$(cat key.pem)" python3 kalshi_orders.py [--since=YYYY-MM-DD] > orders.json
Prints a JSON list, one item per BUY order created since --since (default: 3 days ago):
  order_id, ticker, title, side (Yes/No), submitted_ct, limit_price, order_qty, filled_qty, avg_fill_price (per contract, before fee),
  fees, total_cost (fill cost + fees), price_paid (total_cost / filled_qty), status, cancel_ct, first_fill_ct, last_fill_ct, taker_share
status: CONFIRMED_FILLED (all contracts filled) | PARTIAL_FILL (some filled; rest canceled or still resting) |
        CONFIRMED_NO_FILL (canceled/expired with nothing filled) | RESTING (open, nothing filled yet)
"""
import base64, json, os, sys, time, urllib.parse, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

HOST, BASE = "https://api.elections.kalshi.com", "/trade-api/v2"
CT = ZoneInfo("America/Chicago")

def load_key(pem):
    pem = pem.strip().replace("\\n", "\n")
    return serialization.load_pem_private_key(pem.encode(), password=None)
def sign(key, text):                       # Kalshi docs: Ed25519 signs the text; RSA uses RSA-PSS/SHA-256, salt = digest length
    m = text.encode()
    sig = key.sign(m) if isinstance(key, Ed25519PrivateKey) else key.sign(
        m, padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH), hashes.SHA256())
    return base64.b64encode(sig).decode()
def headers(key_id, key, method, path):
    t = str(int(time.time() * 1000))
    return {"KALSHI-ACCESS-KEY": key_id, "KALSHI-ACCESS-TIMESTAMP": t,
            "KALSHI-ACCESS-SIGNATURE": sign(key, t + method + path.split("?")[0]), "User-Agent": "edge-scanner"}
def get(path, key_id=None, key=None):
    for i in range(4):
        h = headers(key_id, key, "GET", BASE + path) if key else {"User-Agent": "edge-scanner"}
        try: return json.load(urllib.request.urlopen(urllib.request.Request(HOST + BASE + path, headers=h), timeout=30))
        except urllib.error.HTTPError as e:
            if e.code == 429 and i < 3: time.sleep(2 * (i + 1)); continue
            raise RuntimeError(f"Kalshi {e.code} on {path.split('?')[0]}: {e.read()[:200].decode(errors='ignore')}")
def paged(path, field, key_id, key):
    out, cur = [], ""
    for _ in range(50):
        d = get(path + (f"&cursor={urllib.parse.quote(cur)}" if cur else ""), key_id, key)
        out += d.get(field, []); cur = d.get("cursor")
        if not cur: break
    return out

def f(x):
    try: return float(x)
    except (TypeError, ValueError): return 0.0
def ct(iso): return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(CT).strftime("%Y-%m-%d %H:%M") if iso else None

def summarize(order, fills):
    """One order (+ its fills) -> row. Pure, unit-tested."""
    side = (order.get("side") or "").lower()
    limit = f(order.get("yes_price_dollars") if side == "yes" else order.get("no_price_dollars"))
    filled, init = f(order.get("fill_count_fp")), f(order.get("initial_count_fp"))
    cost = f(order.get("taker_fill_cost_dollars")) + f(order.get("maker_fill_cost_dollars"))
    fees = f(order.get("taker_fees_dollars")) + f(order.get("maker_fees_dollars"))
    st = order.get("status")
    if filled <= 0: status = "RESTING" if st == "resting" else "CONFIRMED_NO_FILL"
    elif filled + 1e-9 >= init: status = "CONFIRMED_FILLED"
    else: status = "PARTIAL_FILL"
    times = sorted(x.get("created_time") for x in fills if x.get("created_time"))
    taker = sum(f(x.get("count_fp")) for x in fills if x.get("is_taker"))
    return dict(order_id=order.get("order_id"), ticker=order.get("ticker"), side=side.capitalize(),
                submitted_ct=ct(order.get("created_time")), limit_price=round(limit, 4), order_qty=init, filled_qty=filled,
                avg_fill_price=round(cost / filled, 4) if filled else None, fees=round(fees, 4), total_cost=round(cost + fees, 4),
                price_paid=round((cost + fees) / filled, 4) if filled else None, status=status,
                cancel_ct=ct(order.get("last_update_time")) if st == "canceled" else None,
                first_fill_ct=ct(times[0]) if times else None, last_fill_ct=ct(times[-1]) if times else None,
                taker_share=round(taker / filled, 2) if filled else None)

if __name__ == "__main__":
    key_id, pem = os.environ.get("KALSHI_KEY_ID", "").strip(), os.environ.get("KALSHI_PRIVATE_KEY", "")
    if not key_id or "BEGIN" not in pem: sys.exit("missing KALSHI_KEY_ID or KALSHI_PRIVATE_KEY")
    key = load_key(pem)
    since = next((a[8:] for a in sys.argv[1:] if a.startswith("--since=")), None)
    t0 = datetime.fromisoformat(since).replace(tzinfo=CT) if since else datetime.now(timezone.utc) - timedelta(days=3)
    m = int(t0.timestamp())
    orders = [o for o in paged(f"/portfolio/orders?min_ts={m}&limit=200", "orders", key_id, key) if o.get("action") == "buy"]
    fills = paged(f"/portfolio/fills?min_ts={m}&limit=1000", "fills", key_id, key)
    by = {}
    for x in fills: by.setdefault(x.get("order_id"), []).append(x)
    rows, titles = [], {}
    for o in orders:
        r = summarize(o, by.get(o.get("order_id"), []))
        if r["ticker"] not in titles:
            try: titles[r["ticker"]] = get(f"/markets/{r['ticker']}")["market"].get("title")   # public call, no key
            except Exception: titles[r["ticker"]] = None
        r["title"] = titles[r["ticker"]]; rows.append(r)
    print(json.dumps(rows, indent=1))
