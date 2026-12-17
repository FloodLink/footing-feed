#!/usr/bin/env python3
"""Footing's past runs for the FloodLink map's timeline (owner 2026-12-17: a play button and a slider over past forecasts;
Footing's past runs public on this feed for 30 days). Copies the feed just built to frames/<cycle>.json, drops runs older
than --days, and writes frames/index.json {days, frames: [{cycle, generated, file, districts, places, rain}]}, oldest first.
--rain: the run's 6-day precipitation (rain6d.py), kept as frames/<cycle>.rain.json (rain = that file name, or null).
--raindays: the run's 24-hour totals (rain6d.py --days-out), kept as frames/<cycle>.raindays.png (raindays = that name, or null).
A run already in frames/ is kept as first published (its `generated` = when the map first showed it); a forced re-publish of
the same run does not overwrite it. The frames live on branch `frames` as ONE commit, replaced every time, so the repo does
not grow. Standard library only.
  python3 frames.py --feed _site/footing_districts.json --dir _frames/frames [--rain _site/footing_rain6d.json]
                    [--raindays _site/footing_raindays.png] [--days 30]
"""
import argparse, json, shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--feed", required=True); ap.add_argument("--dir", required=True); ap.add_argument("--days", type=int, default=30)
ap.add_argument("--rain"); ap.add_argument("--raindays")
a = ap.parse_args()
cycle = str(json.load(open(a.feed))["run"]["cycle"])
d = Path(a.dir); d.mkdir(parents=True, exist_ok=True)
new = d / f"{cycle}.json"
if new.exists():
    print(f"frames: {cycle} already kept as first published")
else:
    shutil.copyfile(a.feed, new)
rain = d / f"{cycle}.rain.json"
if a.rain and Path(a.rain).exists() and not rain.exists():
    shutil.copyfile(a.rain, rain)
raindays = d / f"{cycle}.raindays.png"
if a.raindays and Path(a.raindays).exists() and not raindays.exists():
    shutil.copyfile(a.raindays, raindays)
cut = (datetime.now(timezone.utc) - timedelta(days=a.days)).strftime("%Y%m%d%H")
frames = []
for f in sorted(d.glob("[0-9]" * 10 + ".json")):
    r, rd = f.with_name(f"{f.stem}.rain.json"), f.with_name(f"{f.stem}.raindays.png")
    if f.stem < cut:
        f.unlink(); r.unlink(missing_ok=True); rd.unlink(missing_ok=True); continue
    x = json.load(open(f))
    frames.append({"cycle": f.stem, "generated": x.get("generated"), "file": f.name,
                   "districts": len(x.get("districts") or {}), "places": len(x.get("places") or {}),
                   "rain": r.name if r.exists() else None, "raindays": rd.name if rd.exists() else None})
json.dump({"days": a.days, "frames": frames}, open(d / "index.json", "w"), separators=(",", ":"))
print(f"frames: {len(frames)} runs kept ({frames[0]['cycle']} … {frames[-1]['cycle']}), last {a.days} days")
