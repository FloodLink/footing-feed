#!/usr/bin/env python3
"""Precipitation over the next 6 days, from the same ECMWF run as Footing's feed (owner 2026-12-17: "build the 6 days rain
layer now", a layer to toggle on the FloodLink map; plain rain, "just show where is raining"; the judgement of risk stays
with the purple). ECMWF IFS open data (CC BY 4.0), 0.25°: total precipitation `tp` is accumulated from the start of the run,
so the 0–144 h total is the 144 h field alone, the same water Footing's model sums (rain = Δtp per 3 h, snow included).
One GRIB field (byte range from the run's .index), averaged over 2 × 2 cells → 0.5° (rows 90 → −90.0, the −90 row dropped),
whole mm, < 1 mm = 0. Output: {header: {cycle, hours, nx, ny, lo1, la1, dx, dy, units, source}, data: [ny × nx ints]}.
--days-out (owner 2026-12-17: the map's ⇄ swap steps through the run's days): the same run's 24-hour totals, day k =
tp(24 k h) − tp(24 (k − 1) h), same 0.5° grid and rounding, as ONE 8-bit grey PNG, 720 wide × 6 × 360 tall (day 1 on top),
whole mm capped at 255. A PNG is ~0.3 MB a run against ~3 MB of JSON, so 30 days of past runs fit on GitHub Pages. Days are
rounded one by one, so they add up to the 6-day file within a few mm.
  python3 rain6d.py --feed footing_districts.json --out footing_rain6d.json [--days-out footing_raindays.png]
  (needs numpy + rasterio)
"""
import argparse, json, tempfile, time, urllib.request

import numpy as np, rasterio

EC = "https://data.ecmwf.int/forecasts/{d}/{h}z/ifs/0p25/oper/{d}{h}0000-{f}h-oper-fc"
HOURS = 144
DAYS = HOURS // 24


def get(url, rng=None):
    req = urllib.request.Request(url, headers={"Range": f"bytes={rng[0]}-{rng[0] + rng[1] - 1}"} if rng else {})
    for k in range(6):
        try:
            return urllib.request.urlopen(req, timeout=120).read()
        except Exception:
            if k == 5: raise
            time.sleep(5 * 2 ** k)


def tp_mm(cycle, f):
    """The run's accumulated precipitation at step f h, mm, 721 × 1440 (rows 90 → −90, columns −180 → 179.75)."""
    base = EC.format(d=cycle[:8], h=cycle[8:10], f=f)
    rec = next(r for r in map(json.loads, get(base + ".index").decode().splitlines()) if r["param"] == "tp")
    with tempfile.NamedTemporaryFile(suffix=".grb2") as fh:
        fh.write(get(base + ".grib2", (rec["_offset"], rec["_length"]))); fh.flush()
        with rasterio.open(fh.name) as s:
            tp = s.read(1).astype(np.float64) * 1000                 # m → mm
    assert tp.shape == (721, 1440), tp.shape
    return tp


def half_degree(mm):
    """0.25° → 0.5° mean (the −90 row dropped), whole mm, < 1 mm = 0."""
    m = mm[:720].clip(0).reshape(360, 2, 720, 2).mean(axis=(1, 3))
    return np.where(m < 1, 0, np.rint(m)).astype(int)


ap = argparse.ArgumentParser(); ap.add_argument("--feed", required=True); ap.add_argument("--out", required=True)
ap.add_argument("--days-out", help="also write the run's 24-hour totals as one PNG (day 1 on top)")
a = ap.parse_args()
cycle = str(json.load(open(a.feed))["run"]["cycle"])
tp = tp_mm(cycle, HOURS)
q = half_degree(tp)
out = {"header": {"cycle": cycle, "hours": HOURS, "nx": 720, "ny": 360, "lo1": -179.875, "la1": 89.875, "dx": 0.5, "dy": 0.5,
                  "units": "mm (total precipitation, rain + snow as water, 0.5° mean)",
                  "source": "ECMWF IFS open data 0.25° (CC BY 4.0), the run of Footing's feed"},
          "data": q.ravel().tolist()}
json.dump(out, open(a.out, "w"), separators=(",", ":"))
print(f"rain6d: run {cycle}, 0–{HOURS} h, world max {tp.max():.0f} mm (0.25°), cells ≥ 1 mm {int((q > 0).sum()):,} of {q.size:,}")

if a.days_out:
    prev, days = np.zeros_like(tp), []
    for k in range(1, DAYS + 1):
        cur = tp if k == DAYS else tp_mm(cycle, 24 * k)
        days.append(half_degree(cur - prev)); prev = cur
    stack = np.vstack(days)
    gap = int(np.abs(stack.reshape(DAYS, 360, 720).sum(0) - q).max())
    with rasterio.Env(GDAL_PAM_ENABLED="NO"):                    # no .aux.xml next to the PNG
        with rasterio.open(a.days_out, "w", driver="PNG", width=720, height=stack.shape[0], count=1, dtype="uint8",
                           ZLEVEL=9) as s:
            s.write(stack.clip(0, 255).astype(np.uint8), 1)
    print(f"rain days: {DAYS} × 24 h, max {stack.max()} mm/day ({int((stack > 255).sum())} cells capped at 255), "
          f"days vs 6-day total within {gap} mm")
