"""Unit tests for the edge scanner audit fixes. Run: python3 -m pytest -q test_scanner.py"""
import json, math, os, sys
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(__file__))
import scan as S, fills as F, close as C

NOW = datetime(2026, 12, 19, 18, 41, tzinfo=timezone.utc)
G = dict(lg="CBB", home="Towson Tigers", away="George Mason Patriots")
OTHER = {G["home"]: G["away"], G["away"]: G["home"]}
def iso(dt): return dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")

# ---------- devig: known values, complementary ----------
def test_devig_even_market_is_50_50():
    a, b = S.devig(1.909, 1.909); assert abs(a - 0.5) < 1e-9 and abs(b - 0.5) < 1e-9
def test_devig_complementary_and_shin_vs_proportional():
    a, b = S.devig(1.602, 2.37); pa, pb = S.devig_prop(1.602, 2.37)
    assert abs(a + b - 1) < 1e-12 and abs(pa + pb - 1) < 1e-12
    assert abs(pa - 0.5967) < 1e-3                      # (1/1.602)/((1/1.602)+(1/2.37))
    assert a > pa                                       # Shin gives the favourite a bit more than proportional
    assert abs(a - pa) < 0.01                           # ...but on a low-vig main line the two are within 1 point

# ---------- Pinnacle outcome parsing: periods, alt lines, spread signs, totals ----------
def mk(outcomes, changed=None):
    changed = changed or iso(NOW - timedelta(minutes=5))
    return {str(i): {"players": {"0": {"bookmakerOutcomeId": oid, "price": px, "active": True, "bookmakerChangedAt": changed}}} for i, (oid, px) in enumerate(outcomes)}
def test_full_game_only():
    assert S.parse_pinnacle_market("line/4/493/1/2/1/moneyline", mk([("home", 1.6), ("away", 2.4)]), NOW)[0] is None   # period 1 = first half
    r, _ = S.parse_pinnacle_market("line/4/493/1/2/0/moneyline", mk([("home", 1.6), ("away", 2.4)]), NOW); assert r[0] == "moneyline" and r[2] is False
def test_alternate_line_flag():
    r, _ = S.parse_pinnacle_market("altLine/4/493/1/2/3/0/spreads", mk([("-6.5/home", 2.3), ("-6.5/away", 1.65)]), NOW); assert r[2] is True
def test_stale_price_rejected():
    r, why = S.parse_pinnacle_market("line/4/493/1/2/0/totals", mk([("150.5/over", 1.9), ("150.5/under", 1.9)], changed=iso(NOW - timedelta(hours=5))), NOW)
    assert r is None and "stale" in why
def test_negative_home_spread():
    (s1, x1, _), (s2, x2, _) = S.pinnacle_sides("spreads", {"-4.5/home": 1.9, "-4.5/away": 1.9})
    assert (s1, x1, s2, x2) == ("home", -4.5, "away", 4.5)
def test_positive_home_spread():
    (s1, x1, _), (s2, x2, _) = S.pinnacle_sides("spreads", {"3.5/home": 1.9, "3.5/away": 1.9})
    assert (s1, x1, s2, x2) == ("home", 3.5, "away", -3.5)
def test_spread_outcomes_with_different_lines_rejected():
    try: S.pinnacle_sides("spreads", {"-4.5/home": 1.9, "4.5/away": 1.9}); assert False
    except ValueError: pass
def test_over_under():
    (s1, x1, d1), (s2, x2, d2) = S.pinnacle_sides("totals", {"154.5/under": 1.96, "154.5/over": 1.84})
    assert (s1, x1, d1, s2, x2, d2) == ("over", 154.5, 1.84, "under", 154.5, 1.96)
def test_moneyline_needs_home_and_away():
    try: S.pinnacle_sides("moneyline", {"home": 1.5, "draw": 4.0}); assert False
    except ValueError: pass
def test_integer_lines_excluded():
    assert S.half_line(4.5) and S.half_line(-130.5) and not S.half_line(4.0) and not S.half_line(None)

# ---------- Kalshi YES/NO mapping ----------
NAMES = {"TOWS": G["home"], "GMU": G["away"]}
def test_kalshi_home_yes_no():
    (k1, l1, s1), (k2, l2, s2) = S.kalshi_sides("h2h", "TOWS", None, NAMES, OTHER)
    assert (k1, s1) == (("h2h", "towson tigers", None), "Yes") and (k2, s2) == (("h2h", "george mason patriots", None), "No")
def test_kalshi_away_yes_no():
    (k1, _, s1), (k2, _, s2) = S.kalshi_sides("h2h", "GMU", None, NAMES, OTHER)
    assert k1[1] == "george mason patriots" and s1 == "Yes" and k2[1] == "towson tigers" and s2 == "No"
def test_kalshi_spread_yes_is_minus_no_is_plus():   # "Kentucky wins by over 1.5 points", floor_strike 1.5 (verified on the live market)
    names = {"UK": "Kentucky Wildcats", "UNC": "North Carolina Tar Heels"}; oth = {"Kentucky Wildcats": "North Carolina Tar Heels", "North Carolina Tar Heels": "Kentucky Wildcats"}
    (k1, l1, s1), (k2, l2, s2) = S.kalshi_sides("spreads", "UK2", 1.5, names, oth)
    assert k1 == ("spreads", "kentucky wildcats", -1.5) and s1 == "Yes" and k2 == ("spreads", "north carolina tar heels", 1.5) and s2 == "No"
def test_kalshi_total_yes_over_no_under():
    (k1, _, s1), (k2, _, s2) = S.kalshi_sides("totals", "155", 155.5, NAMES, OTHER)
    assert k1 == ("totals", "over", 155.5) and s1 == "Yes" and k2 == ("totals", "under", 155.5) and s2 == "No"
def test_kalshi_integer_strike_skipped():
    assert S.kalshi_sides("totals", "155", 155.0, NAMES, OTHER) == []

# ---------- Polymarket long/short mapping (verified on the live Towson markets) ----------
def test_polymarket_spread_long_side_keeps_line_short_side_flips():
    long_s = {"long": True, "description": "+4.50"}; short_s = {"long": False, "description": "-4.50"}
    assert S.polymarket_side_key("spreads", long_s, 4.5, "George Mason Patriots")[0] == ("spreads", "george mason patriots", 4.5)
    assert S.polymarket_side_key("spreads", short_s, 4.5, "Towson Tigers")[0] == ("spreads", "towson tigers", -4.5)
def test_polymarket_negative_spread():
    assert S.polymarket_side_key("spreads", {"long": True}, -3.5, "George Mason Patriots")[0] == ("spreads", "george mason patriots", -3.5)
    assert S.polymarket_side_key("spreads", {"long": False}, -3.5, "Towson Tigers")[0] == ("spreads", "towson tigers", 3.5)
def test_polymarket_yes_no_moneyline():
    assert S.polymarket_side_key("h2h", {"long": True}, None, "George Mason Patriots")[0] == ("h2h", "george mason patriots", None)
    assert S.polymarket_side_key("h2h", {"long": False}, None, "Towson Tigers")[0] == ("h2h", "towson tigers", None)
def test_polymarket_over_under():
    assert S.polymarket_side_key("totals", {"long": True, "description": "Over"}, 130.5, None)[0] == ("totals", "over", 130.5)
    assert S.polymarket_side_key("totals", {"long": False, "description": "Under"}, 130.5, None)[0] == ("totals", "under", 130.5)

# ---------- ambiguous team matching is rejected ----------
def test_kalshi_ambiguous_name_rejected():
    g = dict(lg="CBB", home="Texas A&M Aggies", away="Texas Longhorns")
    assert S.kname("Texas", g) is None or S.kname("Texas", g) == "Texas Longhorns"   # never maps to both
    g2 = dict(lg="CBB", home="Miami Hurricanes", away="Miami (OH) RedHawks")
    assert S.kname("Miami", g2) is None
def test_polymarket_ambiguous_team_rejected():
    g = dict(lg="CBB", home="Miami Hurricanes", away="Miami (OH) RedHawks")
    assert S.pm_team({"team": {"name": "Miami", "alias": ""}}, g) is None
def test_orient_ok_flipped_ambiguous_nomatch():
    t = datetime(2026, 12, 19, 20, 30, tzinfo=timezone.utc); e = dict(home_team="George Mason Patriots", away_team="Towson Tigers", commence_time="2026-12-19T20:30:00Z")
    assert S.orient("George Mason Patriots", "Towson Tigers", t, [e])[0] == "ok"
    assert S.orient("Towson Tigers", "George Mason Patriots", t, [e])[0] == "flipped"
    assert S.orient("Towson Tigers", "Nobody", t + timedelta(hours=2), [e])[0] == "nomatch"
    assert S.orient("Towson Tigers", "George Mason Patriots", t, [e, dict(e)])[0] == "ambiguous"

# ---------- Towson and UNC replays (values from the Paper sheet and Kalshi's public trades) ----------
def test_towson_replay_quarantined_as_team_flip():
    # 12:41 CT alert: Pinnacle (as parsed) Towson 70.25%; Kalshi 'George Mason wins' NO (= Towson) bid 0.30 ask 0.31 (traded 0.31 all afternoon)
    ml = [dict(venue="Kalshi", side="Towson Tigers", fair=0.7025, bid=0.30, ask=0.31)]
    why = S.sanity_check(ml); assert why and "team flip" in why
    r = dict(prop=False, take=0.7025 - 0.31 - S.kfee(0.31), post=-1); assert S.classify(r) == "QUARANTINE"
def test_towson_spread_row_quarantined():
    r = dict(prop=False, take=0.3478, post=-1); assert S.classify(r) == "QUARANTINE"
def test_unc_replay_contradicted_by_exchange():
    # 11:41 CT: Pinnacle (as parsed) UNC 52.0%; Kalshi 'Kentucky wins' traded 0.54, 'North Carolina wins' 0.47-0.48; Odds API home = UNC but OddsPapi listed Kentucky first
    ml = [dict(venue="Kalshi", side="North Carolina Tar Heels", fair=0.52, bid=0.47, ask=0.48)]
    assert S.sanity_check(ml) is None                   # a 4-point gap alone does NOT trip the 10% sanity check...
    assert S.orientation_vote(ml) == "contradicted"     # ...but with the team order unconfirmed, the exchange points the other way
def test_confirmed_orientation_passes():
    assert S.orientation_vote([dict(venue="Polymarket", side="Seattle", fair=0.637, bid=0.64, ask=0.65)]) == "confirmed"
def test_near_5050_unconfirmed_orientation_is_unverifiable():
    assert S.orientation_vote([dict(venue="Kalshi", side="X", fair=0.53, bid=0.50, ask=0.51)]) == "unverifiable"

# ---------- POST pricing on a stub book (Dec 19 15:18 rows logged 22-25% "edges") ----------
def test_stub_book_post_is_quarantined():
    px, post = S.post_price(0.4955, 0.24, 0.75, lambda p: 0)
    assert px == 0.25 and post > 0.2
    assert S.classify(dict(prop=False, take=0.4955 - 0.75 - S.pmfee(0.75), post=post)) == "QUARANTINE"
def test_normal_post():
    px, post = S.post_price(0.5146, 0.47, 0.49, lambda p: 0)
    assert px == 0.48 and abs(post - 0.0346) < 1e-9 and S.classify(dict(prop=False, take=0.5146 - 0.49 - S.pmfee(0.49), post=post)) == "POST"
def test_thresholds_unchanged():
    assert (S.TAKE_MIN, S.POST_MIN) == (0.02, 0.03)
    assert S.classify(dict(prop=False, take=0.02, post=-1)) == "TAKE" and S.classify(dict(prop=False, take=0.019, post=-1)) is None

# ---------- fees: order quantity, rounding, maker vs taker ----------
def test_kalshi_taker_fee_matches_real_fill():
    # Johnny's real Kalshi fill Dec 19: 1.93 contracts at $0.50, fee charged $0.0338 (= 0.07 x 1.93 x 0.25, no cent rounding)
    assert abs(S.kfee(0.50) * 1.93 - 0.0338) < 0.0002
    # second real fill: 2.05 contracts at $0.47, fee $0.0358
    assert abs(S.kfee(0.47) * 2.05 - 0.0358) < 0.0002
def test_kalshi_maker_fee():
    assert abs(S.kfee(0.45, S.K_MAKER) - 0.0044) < 1e-9                    # 0.0175*0.45*0.55 = 0.00433 -> up to 0.0044
def test_polymarket_fee_bankers_rounding_per_order():
    assert abs(S.pmfee(0.50) * 2 - 0.06) < 1e-12                           # 0.11*2*0.25 = 0.055 -> $0.06 (round half to even: 5.5 -> 6)
    assert abs(S.pmfee(0.50, 0.09) * 2 - 0.04) < 1e-12                     # 0.045 -> $0.04 (4.5 -> 4)
    assert abs(S.pmfee(0.21) * 4 - 0.07) < 1e-12                           # 0.11*4*0.21*0.79 = 0.0730 -> $0.07
def test_order_cost_stored_separately():
    oc = S.order_cost(0.48, S.pmfee); assert oc == dict(qty=2, gross=0.96, fee=0.05, total=1.01)

# ---------- CLV: same snapshot, ordering, missing close ----------
E = [dict(game="A @ B", side="Under 130.5", market="totals (alt)", fair=0.47, snap_ct="2026-12-19 13:41", run="r1341", min_before=49, closing=False),
     dict(game="A @ B", side="Under 130.5", market="totals (alt)", fair=0.48, snap_ct="2026-12-19 14:11", run="r1411", min_before=19, closing=True)]
def test_same_snapshot_rejected():
    row = dict(sheet="Paper", row=9, game="A @ B", side="Under 130.5", market="totals (alt)", logged_ct="2026-12-19 14:11", run="r1411")
    assert C.pick_close(row, E) is None
def test_close_must_be_after_alert_and_in_window():
    row = dict(sheet="Paper", row=9, game="A @ B", side="Under 130.5", market="totals", logged_ct="2026-12-19 12:41", run="r1241")
    assert C.pick_close(row, E)["fair"] == 0.48                            # the 49-min snapshot is outside the 3-35 min window
def test_missing_close_stays_blank():
    row = dict(sheet="Paper", row=9, game="A @ B", side="Over 130.5", market="totals", logged_ct="2026-12-19 12:41", run="r1241")
    assert C.pick_close(row, E) is None
def test_bets_row_without_alert_time_gets_no_close():
    assert C.pick_close(dict(sheet="Bets", row=20, game="A @ B", side="Under 130.5", market="", logged_ct=None, run=None), E) is None
def test_existing_later_close_not_overwritten():
    row = dict(sheet="Paper", row=9, game="A @ B", side="Under 130.5", market="totals", logged_ct="2026-12-19 12:41", run="r1241", close_at_ct="2026-12-19 14:20")
    assert C.pick_close(row, E) is None
def test_closing_window():
    assert [e["fair"] for e in S.closing_entries([dict(min_before=2), dict(min_before=3, fair=1), dict(min_before=35, fair=2), dict(min_before=36)], NOW)] == [1, 2]

# ---------- fills: a trade at the price never proves a fill ----------
def T(side, yes, n=10): return dict(taker_side=side, yes_price_dollars=f"{yes:.4f}", no_price_dollars=f"{1-yes:.4f}", count_fp=str(n))
def test_kalshi_no_trades_confirmed_no_fill():
    assert F.kalshi_status([], "Yes", 0.45)[0] == "CONFIRMED_NO_FILL"
def test_kalshi_wrong_side_trades_dont_count():
    # takers BUYING yes at 0.45 lift asks; they can't fill our resting YES bid
    assert F.kalshi_status([T("yes", 0.45), T("yes", 0.44)], "Yes", 0.45)[0] == "CONFIRMED_NO_FILL"
def test_kalshi_touch_is_unknown_not_filled():
    s, why = F.kalshi_status([T("no", 0.45)], "Yes", 0.45); assert s == "UNKNOWN" and "touched" in why
def test_kalshi_trade_through_is_unknown_likely():
    s, why = F.kalshi_status([T("no", 0.43)], "Yes", 0.45); assert s == "UNKNOWN" and "THROUGH" in why
def test_kalshi_no_side():
    assert F.kalshi_status([T("yes", 0.56)], "No", 0.45)[0] == "UNKNOWN"     # NO at 0.44 <= 0.45, taker bought YES = sold NO into bids
    assert F.kalshi_status([T("no", 0.56)], "No", 0.45)[0] == "CONFIRMED_NO_FILL"
def test_polymarket_statuses():
    posted, start = datetime(2026, 12, 19, 18, 0, tzinfo=timezone.utc), datetime(2026, 12, 19, 20, 0, tzinfo=timezone.utc)
    now = datetime(2026, 12, 19, 19, 50, tzinfo=timezone.utc)
    st = {"lowPx": {"value": "0.50"}, "lowSetTime": "2026-12-19T18:30:00Z", "highPx": {"value": "0.60"}, "highSetTime": "2026-12-19T19:00:00Z"}
    assert F.polymarket_status(st, "Yes", 0.48, posted, start, now)[0] == "CONFIRMED_NO_FILL"
    assert F.polymarket_status(st, "Yes", 0.50, posted, start, now)[0] == "UNKNOWN"
    assert F.polymarket_status(st, "Yes", 0.48, posted, start, start + timedelta(minutes=1))[0] == "UNKNOWN"

# ---------- Kalshi order import (read-only) ----------
import kalshi_orders as KO
from cryptography.hazmat.primitives.asymmetric import ed25519, rsa, padding as _pad
from cryptography.hazmat.primitives import hashes as _h, serialization as _ser
import base64 as _b64
def _pem(k): return k.private_bytes(_ser.Encoding.PEM, _ser.PrivateFormat.PKCS8, _ser.NoEncryption()).decode()
def test_kalshi_signature_ed25519_verifies():
    k = ed25519.Ed25519PrivateKey.generate(); key = KO.load_key(_pem(k))
    h = KO.headers("kid", key, "GET", "/trade-api/v2/portfolio/fills?limit=5")
    k.public_key().verify(_b64.b64decode(h["KALSHI-ACCESS-SIGNATURE"]), (h["KALSHI-ACCESS-TIMESTAMP"] + "GET/trade-api/v2/portfolio/fills").encode())
def test_kalshi_signature_rsa_pss_verifies():
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048); key = KO.load_key(_pem(k))
    h = KO.headers("kid", key, "GET", "/trade-api/v2/portfolio/orders")
    k.public_key().verify(_b64.b64decode(h["KALSHI-ACCESS-SIGNATURE"]), (h["KALSHI-ACCESS-TIMESTAMP"] + "GET/trade-api/v2/portfolio/orders").encode(),
                          _pad.PSS(mgf=_pad.MGF1(_h.SHA256()), salt_length=_pad.PSS.DIGEST_LENGTH), _h.SHA256())
def O(status, init, filled, side="no", cost=0.0, fee=0.0):
    return dict(order_id="o1", ticker="KX-T", side=side, action="buy", status=status, yes_price_dollars="0.5500", no_price_dollars="0.4500",
                initial_count_fp=str(init), fill_count_fp=str(filled), maker_fill_cost_dollars=str(cost), maker_fees_dollars=str(fee),
                created_time="2026-12-19T19:00:00Z", last_update_time="2026-12-19T20:30:00Z")
def test_order_fully_filled():
    r = KO.summarize(O("executed", 2, 2, cost=0.90, fee=0.01), [dict(created_time="2026-12-19T19:20:00Z", count_fp="2", is_taker=False)])
    assert r["status"] == "CONFIRMED_FILLED" and r["limit_price"] == 0.45 and r["avg_fill_price"] == 0.45 and r["price_paid"] == 0.455 and r["first_fill_ct"] == "2026-12-19 13:20"
def test_order_partial():
    assert KO.summarize(O("canceled", 2, 1, cost=0.45), [])["status"] == "PARTIAL_FILL"
def test_order_canceled_unfilled_is_confirmed_no_fill():
    r = KO.summarize(O("canceled", 2, 0), []); assert r["status"] == "CONFIRMED_NO_FILL" and r["cancel_ct"] == "2026-12-19 14:30" and r["price_paid"] is None
def test_order_resting():
    assert KO.summarize(O("resting", 2, 0), [])["status"] == "RESTING"
