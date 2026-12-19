"""Closing-price (CLV) writer. Deterministic, so the rules are not left to judgment.
usage: python3 close.py open_rows.json fair.json   -> prints writes.json content
open_rows.json = [{"sheet": "Paper"|"Bets", "row": 12, "game": "...", "side": "...", "market": "totals (alt)"|"" ,
                   "logged_ct": "YYYY-MM-DD HH:MM" (alert time; Bets: the matching Paper alert's time, or null),
                   "run": "<alert run id>" or null, "close_at_ct": existing close snapshot time or null}, ...]
Rules (audit, Dec 19):
  - a closing observation must come from a snapshot taken 3-35 min before start ("closing": true in fair.json)
  - it must be strictly AFTER the alert (snapshot time > alert time) and from a different scan run (never the same snapshot)
  - a later snapshot replaces an earlier close only if it is closer to the start; the alert's own Fair/Cost are never touched
  - no valid snapshot -> nothing is written (CLV stays blank)
  - Bets rows without a matching Paper alert time get no close (we can't prove the snapshot came after the bet)
"""
import json, re, sys, unicodedata
from datetime import datetime

def norm(s): return re.sub(r"[^a-z0-9 .+-]", "", unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()).strip()
def same_game(a, b): return norm(a) == norm(b)
def base_market(m): return (m or "").replace(" (alt)", "").strip()

def pick_close(row, entries):
    """Return the fair.json entry to use as this row's close, or None."""
    if not row.get("logged_ct"): return None
    t_alert = datetime.strptime(row["logged_ct"][:16], "%Y-%m-%d %H:%M")
    best = None
    for e in entries:
        if not e.get("closing"): continue
        if not same_game(e["game"], row["game"]) or norm(e["side"]) != norm(row["side"]): continue
        if row.get("market") and base_market(e["market"]) != base_market(row["market"]): continue
        if row.get("run") and e.get("run") == row["run"]: continue                       # same snapshot as the alert
        t_snap = datetime.strptime(e["snap_ct"][:16], "%Y-%m-%d %H:%M")
        if t_snap <= t_alert: continue                                                    # must be strictly after the alert
        if best is None or e["min_before"] < best["min_before"]: best = e
    if best and row.get("close_at_ct"):
        if datetime.strptime(best["snap_ct"][:16], "%Y-%m-%d %H:%M") <= datetime.strptime(row["close_at_ct"][:16], "%Y-%m-%d %H:%M"):
            return None                                                                   # existing close is as late or later: keep it
    return best

if __name__ == "__main__":
    rows, entries = json.load(open(sys.argv[1])), json.load(open(sys.argv[2]))
    out = []
    for r in rows:
        e = pick_close(r, entries)
        if e: out.append(dict(sheet=r["sheet"], row=r["row"], close_fair=e["fair"], close_at_ct=e["snap_ct"], close_min_before=e["min_before"]))
    print(json.dumps(out, indent=1))
