#!/usr/bin/env python3
"""Footing's past runs for the FloodLink map's timeline (owner 2026-12-17: a play button and a slider over past forecasts;
Footing's past runs public on this feed for 30 days). Copies the feed just built to frames/<cycle>.json, drops runs older
than --days, and writes frames/index.json {days, frames: [{cycle, generated, file, districts, places}]}, oldest first.
A run already in frames/ is kept as first published (its `generated` = when the map first showed it); a forced re-publish of
the same run does not overwrite it. The frames live on branch `frames` as ONE commit, replaced every time, so the repo does
not grow. Standard library only.
  python3 frames.py --feed _site/footing_districts.json --dir _frames/frames [--days 30]
"""
import argparse, json, shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--feed", required=True); ap.add_argument("--dir", required=True); ap.add_argument("--days", type=int, default=30)
a = ap.parse_args()
cycle = str(json.load(open(a.feed))["run"]["cycle"])
d = Path(a.dir); d.mkdir(parents=True, exist_ok=True)
new = d / f"{cycle}.json"
if new.exists():
    print(f"frames: {cycle} already kept as first published")
else:
    shutil.copyfile(a.feed, new)
cut = (datetime.now(timezone.utc) - timedelta(days=a.days)).strftime("%Y%m%d%H")
frames = []
for f in sorted(d.glob("[0-9]" * 10 + ".json")):
    if f.stem < cut:
        f.unlink(); continue
    x = json.load(open(f))
    frames.append({"cycle": f.stem, "generated": x.get("generated"), "file": f.name,
                   "districts": len(x.get("districts") or {}), "places": len(x.get("places") or {})})
json.dump({"days": a.days, "frames": frames}, open(d / "index.json", "w"), separators=(",", ":"))
print(f"frames: {len(frames)} runs kept ({frames[0]['cycle']} … {frames[-1]['cycle']}), last {a.days} days")
