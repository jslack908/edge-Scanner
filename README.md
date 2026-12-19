# edge-scanner

Alert-only scanner: Pinnacle no-vig prices (OddsPapi, The Odds API backup) vs Polymarket US + Kalshi. Never places bets.

- `scan.py ODDSAPI_KEY ODDSPAPI_KEY` - one scan (games 5-125 min out); writes fair.json, alerts.json, paper.json
- `fills.py` - POST fill check (reads posts.json)
- `settle.py` - settles Paper rows (reads pending.json)
- `plan.py ODDSAPI_KEY ODDSPAPI_KEY` - daily slate plan (free calls only)

Keys are passed as arguments by the scheduled tasks; never commit them.
