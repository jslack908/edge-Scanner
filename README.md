# edge-scanner

Alert-only scanner: Pinnacle no-vig prices (OddsPapi, The Odds API backup) vs Polymarket US + Kalshi. Never places bets.

- `scan.py ODDSAPI_KEY ODDSPAPI_KEY` - one scan (games 5-125 min out); writes fair.json, alerts.json, paper.json, diag.json, diagnostics.json
- `fills.py` - POST fill check from public data (reads posts.json); prints `row STATUS detail`, STATUS = CONFIRMED_NO_FILL or UNKNOWN
- `close.py open_rows.json fair.json` - closing prices for CLV (3-35 min before start, strictly after the alert, never the same snapshot)
- `kalshi_orders.py` - Johnny's own Kalshi orders + fills with a READ-ONLY key (env KALSHI_KEY_ID, KALSHI_PRIVATE_KEY); GET calls only
- `settle.py` - settles Paper rows (reads pending.json)
- `plan.py ODDSAPI_KEY ODDSPAPI_KEY` - daily slate plan (free calls only)
- `test_scanner.py` - unit tests: `python3 -m pytest -q test_scanner.py`

Dec 19 audit: team-order check vs Odds API + exchange moneyline, QUARANTINE (>= 7% or Pinnacle vs exchange gap > 10 pts) instead of CHECK alerts,
full-game/.5-line/outcome validation, stale-price check, no fuzzy Kalshi matching, order-level fee rounding, closing-window CLV, honest fill statuses.

Keys are passed as arguments by the scheduled tasks; never commit them.
