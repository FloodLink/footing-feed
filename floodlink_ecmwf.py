#!/usr/bin/env python3
"""FloodLink's alert engine on ECMWF instead of NOAA GFS (owner 2026-12-18: FloodLink's alerts on the same weather as
Footing's layer; floodlink.org and FloodLink/FloodLink stay untouched until the new tests are done). A SHADOW run: same
rule, same places, same thresholds, NO tweets; only the weather changes, so the two can be compared run by run.

floodlink_engine/livefloodengine_cluster.py is FloodLink's engine copied byte for byte (FloodLink/FloodLink commit
86f3f166a8bb, 2026-01-05) with its places (cities15000.csv, commit 797ff78b9d26). This script imports it and replaces
only `load_gfs_grids`:
  - run = the newest ECMWF IFS open data run (0.25°, CC BY 4.0) whose steps for the window are published;
  - window = the engine's FORECAST_HOURS (6 h) on ECMWF's 3-hourly steps: from s0 = the last step at or before now
    (lead rounded DOWN to 3 h, as GFS rounds to the hour) to s0 + 6 h; rain = tp(s0 + 6) − tp(s0), snow included,
    spread evenly over each 3-hour step for the engine's hourly peak time;
  - soil = ECMWF `vsw` level 1 (volumetric soil water, 0–7 cm, m³/m³) at s0 + 3 and s0 + 6, where GFS gave SOILW
    0–10 cm (m³/m³); the engine's own scaling (÷ 0.6, then 0.95–1.8×) is unchanged. A place
    on a sea cell takes the soil of the land around it (land_fill).
tweepy is replaced by an empty stand-in and TWITTER_ENABLED is forced off, so this run cannot post.
Writes into --state (the engine's files, read back next run for its transitions and 24 h cooldown):
map_alerts.json (the flood alert dots), rain_alerts.json (the Low places with ≥ 5 mm: FloodLink's "Rain alerts"),
rain_6h.json (the window's rain, 0.5°), alerts_comparison_cluster.json.gz (every place's level, gzipped: ~1 MB a run against
10 MB), tweeted_alerts_cluster.json (dry-run registry), and appends one line to runs.jsonl: this run's levels beside FloodLink's
live GFS map at the same moment (its age, and which alert places the two share), for the quiet-days comparison.
history/ (owner 2026-12-18: "store the alerts"): each run's map_alerts.json, rain_alerts.json and rain_6h.json under
history/<run time>/, the last HISTORY_DAYS days, listed oldest first in history/index.json, for the map's timeline and the
place-by-place comparison (~1 MB a run as files, ~0.1 MB compressed in git; the branch is one commit, replaced each run).
  python3 floodlink_ecmwf.py --state <dir>      (needs numpy, pandas, rasterio)
"""
import argparse, gzip, json, os, sys, tempfile, time, types, urllib.request, warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np, rasterio

HERE = Path(__file__).resolve().parent
EC = "https://data.ecmwf.int/forecasts/{d}/{h}z/ifs/0p25/oper/{d}{h}0000-{f}h-oper-fc"
SOURCE = "ECMWF IFS open data 0.25° (CC BY 4.0)"
RAIN_ALERT_MM = 5.0     # FloodLink's map shows a Low place as a rain alert from 5 mm (LOW_LAYER_MIN_RAIN_MM)
STEP = 3
HISTORY_DAYS = 30


def get(url, rng=None, tries=6):
    req = urllib.request.Request(url, headers={"Range": f"bytes={rng[0]}-{rng[0] + rng[1] - 1}"} if rng else {})
    for k in range(tries):
        try:
            return urllib.request.urlopen(req, timeout=120).read()
        except Exception:
            if k == tries - 1: raise
            time.sleep(5 * 2 ** k)


def field(cycle, f, param, levelist=None):
    """One field of the run at step f h, 721 × 1440 (rows 90 → −90, columns −180 → 179.75), as published."""
    base = EC.format(d=cycle.strftime("%Y%m%d"), h=cycle.strftime("%H"), f=f)
    rec = next(r for r in map(json.loads, get(base + ".index").decode().splitlines())
               if r["param"] == param and (levelist is None or r.get("levelist") == levelist))
    with tempfile.NamedTemporaryFile(suffix=".grb2") as fh:
        fh.write(get(base + ".grib2", (rec["_offset"], rec["_length"]))); fh.flush()
        with rasterio.open(fh.name) as s:
            v = s.read(1, masked=True).astype(np.float32).filled(np.nan)
    assert v.shape == (721, 1440), v.shape
    return v


def land_fill(v, passes=4):
    """Sea cells carry vsw = 0 (1,207 of the places sit on one, 2026-12-18); GFS gives them 9999, which FloodLink's engine
    reads as saturated (2,623 places at the top 1.8× soil multiplier). Here a sea cell takes the mean of its land
    neighbours (3 × 3, repeated: up to ~1° inland); cells still without land nearby stay 0."""
    v = np.where(v > 0, v, np.nan)
    for _ in range(passes):
        p = np.pad(v, 1, mode="edge"); p[:, 0], p[:, -1] = p[:, -2], p[:, 1]          # wrap the date line
        nb = np.stack([p[1 + i:p.shape[0] - 1 + i, 1 + j:p.shape[1] - 1 + j] for i in (-1, 0, 1) for j in (-1, 0, 1)])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            v = np.where(np.isnan(v), np.nanmean(nb, axis=0), v)
    return np.nan_to_num(v)


def published(cycle, f):
    try:
        get(EC.format(d=cycle.strftime("%Y%m%d"), h=cycle.strftime("%H"), f=f) + ".index", tries=1)
        return True
    except Exception:
        return False


def release_time(cycle):
    """When ECMWF published the run (Last-Modified of its first step's index; all steps carry the same time)."""
    try:
        req = urllib.request.Request(EC.format(d=cycle.strftime("%Y%m%d"), h=cycle.strftime("%H"), f=0) + ".index", method="HEAD",
                                     headers={"User-Agent": "footing-feed (FloodLink shadow)"})
        lm = urllib.request.urlopen(req, timeout=30).headers.get("Last-Modified")
        return datetime.strptime(lm, "%a, %d %b %Y %H:%M:%S GMT").strftime("%Y-%m-%dT%H:%MZ") if lm else None
    except Exception:
        return None


def newest_run(now, hours):
    """The newest run (00/06/12/18 UTC, up to 2 days back) whose last step for the window is out, and the window start."""
    c = now.replace(minute=0, second=0, microsecond=0, hour=now.hour // 6 * 6)
    for _ in range(8):
        s0 = int((now - c).total_seconds() // 3600) // STEP * STEP
        if published(c, s0 + hours):
            return c, s0
        c -= timedelta(hours=6)
    raise SystemExit("no ECMWF run with the window's steps published in the last 2 days")


def load_ecmwf_grids(forecast_hours):
    """Drop-in for the engine's load_gfs_grids: (grids, lats, lons, times) with grids RAIN_1H / SOILW_WINDOW / _meta."""
    assert forecast_hours % STEP == 0, forecast_hours
    now = datetime.now(timezone.utc)
    cycle, s0 = newest_run(now, forecast_hours)
    ends = list(range(s0 + STEP, s0 + forecast_hours + 1, STEP))
    print(f"🛰️ Using ECMWF run: {cycle:%Y-%m-%d %H}Z | window: +{s0}..+{ends[-1]} h | {SOURCE}")
    tp = {f: field(cycle, f, "tp") * 1000 for f in [s0] + ends if f > 0}       # m → mm, accumulated from the run start
    tp[0] = np.zeros((721, 1440), np.float32)
    rain, soil = [], []
    for e in ends:
        per_h = np.nan_to_num(np.maximum(tp[e] - tp[e - STEP], 0) / STEP)
        rain += [per_h] * STEP
        soil += [land_fill(field(cycle, e, "vsw", "1"))] * STEP
    lat = np.linspace(90, -90, 721, dtype=np.float32); lon = np.arange(1440, dtype=np.float32) * 0.25 - 180
    lons, lats = np.meshgrid(lon, lat)
    hours = list(range(s0 + 1, s0 + forecast_hours + 1))
    times = [(cycle + timedelta(hours=h)).replace(tzinfo=None) for h in hours]
    grids = {"APCP": np.stack(rain), "RAIN_1H": np.stack(rain), "SOILW_WINDOW": np.stack(soil), "SOILW": np.stack(soil),
             "_meta": {"window_steps": hours, "baseline_step": None, "has_baseline": False, "times_window": times,
                       "ecmwf": {"cycle": f"{cycle:%Y%m%d%H}", "from_step": s0, "to_step": ends[-1]}}}
    load_ecmwf_grids.rain = np.nan_to_num(np.maximum(tp[ends[-1]] - tp[s0], 0))   # the window's total, for rain_6h.json
    load_ecmwf_grids.meta = grids["_meta"]["ecmwf"] | {
        "window_utc": [f"{cycle + timedelta(hours=s0):%Y-%m-%dT%H:%MZ}", f"{cycle + timedelta(hours=ends[-1]):%Y-%m-%dT%H:%MZ}"],
        "published_utc": release_time(cycle)}
    return grids, lats, lons, times


def stub_tweepy():
    """The engine imports tweepy at the top; an empty stand-in keeps it importable and makes posting impossible."""
    t = types.ModuleType("tweepy"); e = types.ModuleType("tweepy.errors")
    for n in ("Forbidden", "TooManyRequests", "Unauthorized", "TweepyException"):
        setattr(e, n, type(n, (Exception,), {}))
    t.errors = e
    t.Client = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("shadow run: no X client"))
    sys.modules["tweepy"] = t; sys.modules["tweepy.errors"] = e
    sys.modules.setdefault("pygrib", types.ModuleType("pygrib"))    # GFS GRIB reader, not used here


ap = argparse.ArgumentParser(); ap.add_argument("--state", required=True)
a = ap.parse_args()
state = Path(a.state).resolve(); state.mkdir(parents=True, exist_ok=True)
os.environ["TWITTER_ENABLED"] = "false"
stub_tweepy()
sys.path.insert(0, str(HERE / "floodlink_engine"))
import livefloodengine_cluster as eng                               # noqa: E402

eng.TWITTER_ENABLED = False
eng.load_gfs_grids = load_ecmwf_grids
eng.CSV_PATH = str(HERE / "floodlink_engine" / "cities15000.csv")
eng.COMPARISON_HISTORY = 1
os.chdir(state)
CMP = state / "alerts_comparison_cluster.json"
if (state / (CMP.name + ".gz")).exists():
    CMP.write_bytes(gzip.decompress((state / (CMP.name + ".gz")).read_bytes()))
eng.main()

# The engine writes "NOAA GFS" as its source; name the real one and the run, and keep the big comparison file compact.
meta = getattr(load_ecmwf_grids, "meta", None)
for name in ("map_alerts.json", "alerts_comparison_cluster.json"):
    p = state / name
    d = json.loads(p.read_text())
    d["source"] = SOURCE
    if meta: d["ecmwf"] = meta
    d["shadow"] = "FloodLink rule on ECMWF, no tweets (footing-feed, floodlink_ecmwf.py)"
    if name.startswith("alerts_"):
        rain_alerts = [x for x in d["alerts"] if x.get("dynamic_level") == "Low" and x.get("rain_6h_mm", 0) >= RAIN_ALERT_MM]
        (state / "rain_alerts.json").write_text(json.dumps({k: v for k, v in d.items() if k != "alerts"} | {"alerts": rain_alerts},
                                                           ensure_ascii=False, separators=(",", ":")))
        (state / (name + ".gz")).write_bytes(gzip.compress(json.dumps(d, ensure_ascii=False, separators=(",", ":")).encode(), 9))
        p.unlink()
    else:
        p.write_text(json.dumps(d, ensure_ascii=False, indent=1))
(state / "alerts_comparison_cluster_1.json").unlink(missing_ok=True)

# The window's rain for the map, in the layout of FloodLink's gfs_rain_6h.json (header + flat data, one time slice) at 0.5°
# (mean of 2 × 2 cells, the −90 row dropped), mm with one decimal, < 0.2 mm = 0: ~0.6 MB against NOAA's 57 MB.
r = load_ecmwf_grids.rain[:720].astype(np.float64).reshape(360, 2, 720, 2).mean(axis=(1, 3))
r = np.where(r < 0.2, 0, np.round(r, 1))
(state / "rain_6h.json").write_text(json.dumps({"header": {
    "parameter": "rain_6h_mm", "parameterUnit": "mm", "nx": 720, "ny": 360, "tCount": 1, "tStepHours": meta["to_step"] - meta["from_step"],
    "lo1": -179.875, "la1": 89.875, "dx": 0.5, "dy": 0.5, "forecastHours": meta["to_step"] - meta["from_step"],
    "refTime": datetime.strptime(meta["cycle"], "%Y%m%d%H").strftime("%Y-%m-%dT%H:%M:%SZ"), "times": [meta["window_utc"][1]],
    "window_utc": meta["window_utc"], "source": SOURCE},
    "data": [int(v) if v == int(v) else float(v) for v in r.ravel()]}, separators=(",", ":")))


def map_levels(alerts):
    lv = {}
    for x in alerts:
        if not x.get("resolved"):
            lv[x.get("map_level", "?")] = lv.get(x.get("map_level", "?"), 0) + 1
    return lv


def places(alerts):          # the alert places on the map (name, country) → level
    return {(x.get("name"), x.get("country")): x.get("map_level") for x in alerts if not x.get("resolved")}


now = datetime.now(timezone.utc)
ec_alerts = json.loads((state / "map_alerts.json").read_text())["alerts"]
line = {"at": now.strftime("%Y-%m-%dT%H:%MZ"), "ecmwf": meta, "map": map_levels(ec_alerts)}
try:                                                                    # FloodLink's live GFS map, read-only
    g = json.loads(get("https://raw.githubusercontent.com/FloodLink/FloodLink/main/map_alerts.json", tries=2))
    line["gfs"] = {"timestamp": g.get("timestamp"), "map": map_levels(g.get("alerts", []))}
    try:
        line["gfs"]["age_h"] = round((now - datetime.fromisoformat(g["timestamp"].replace("Z", "+00:00"))).total_seconds() / 3600, 1)
    except Exception:
        pass
    e_pl, g_pl = places(ec_alerts), places(g.get("alerts", []))       # GFS's map may be hours older: see age_h
    line["places"] = {"both": len(e_pl.keys() & g_pl.keys()), "ecmwf_only": len(e_pl.keys() - g_pl.keys()),
                      "gfs_only": len(g_pl.keys() - e_pl.keys())}
except Exception as e:
    line["gfs"] = {"error": str(e)[:120]}
with open(state / "runs.jsonl", "a") as f:
    f.write(json.dumps(line) + "\n")

# This run's files, kept HISTORY_DAYS days (the map's timeline replays them; index.json lists them oldest first).
hist = state / "history"
run_id = now.strftime("%Y%m%dT%H%MZ")
(hist / run_id).mkdir(parents=True, exist_ok=True)
(hist / run_id / "map_alerts.json").write_text(json.dumps(json.loads((state / "map_alerts.json").read_text()), ensure_ascii=False,
                                                          separators=(",", ":")))
for name in ("rain_alerts.json", "rain_6h.json"):
    (hist / run_id / name).write_bytes((state / name).read_bytes())
cut = (now - timedelta(days=HISTORY_DAYS)).strftime("%Y%m%dT%H%MZ")
runs = []
for d in sorted(x for x in hist.iterdir() if x.is_dir()):
    if d.name < cut:
        for f in d.iterdir():
            f.unlink()
        d.rmdir(); continue
    try:
        m = json.loads((d / "map_alerts.json").read_text())
        n_rain = len(json.loads((d / "rain_alerts.json").read_text())["alerts"])
    except Exception:
        continue
    runs.append({"id": d.name, "at": datetime.strptime(d.name, "%Y%m%dT%H%MZ").strftime("%Y-%m-%dT%H:%MZ"), "ecmwf": m.get("ecmwf"),
                 "map": map_levels(m.get("alerts", [])), "rain_alerts": n_rain})
(hist / "index.json").write_text(json.dumps({"days": HISTORY_DAYS, "files": ["map_alerts.json", "rain_alerts.json", "rain_6h.json"],
                                             "runs": runs}, separators=(",", ":")))
print(f"floodlink_ecmwf: {json.dumps(line)} · history {len(runs)} runs")
