#!/usr/bin/env python3
"""Precipitation over the next 6 days, from the same ECMWF run as Footing's feed (owner 2026-12-17: "build the 6 days rain
layer now", a layer to toggle on the FloodLink map; plain rain, "just show where is raining"; the judgement of risk stays
with the purple). ECMWF IFS open data (CC BY 4.0), 0.25°: total precipitation `tp` is accumulated from the start of the run,
so the 0–144 h total is the 144 h field alone, the same water Footing's model sums (rain = Δtp per 3 h, snow included).
One GRIB field (byte range from the run's .index), averaged over 2 × 2 cells → 0.5° (rows 90 → −90.0, the −90 row dropped),
whole mm, < 1 mm = 0. Output: {header: {cycle, hours, nx, ny, lo1, la1, dx, dy, units, source}, data: [ny × nx ints]}.
  python3 rain6d.py --feed footing_districts.json --out footing_rain6d.json      (needs numpy + rasterio)
"""
import argparse, json, tempfile, time, urllib.request

import numpy as np, rasterio

EC = "https://data.ecmwf.int/forecasts/{d}/{h}z/ifs/0p25/oper/{d}{h}0000-{f}h-oper-fc"
HOURS = 144


def get(url, rng=None):
    req = urllib.request.Request(url, headers={"Range": f"bytes={rng[0]}-{rng[0] + rng[1] - 1}"} if rng else {})
    for k in range(6):
        try:
            return urllib.request.urlopen(req, timeout=120).read()
        except Exception:
            if k == 5: raise
            time.sleep(5 * 2 ** k)


ap = argparse.ArgumentParser(); ap.add_argument("--feed", required=True); ap.add_argument("--out", required=True)
a = ap.parse_args()
cycle = str(json.load(open(a.feed))["run"]["cycle"])
base = EC.format(d=cycle[:8], h=cycle[8:10], f=HOURS)
rec = next(r for r in map(json.loads, get(base + ".index").decode().splitlines()) if r["param"] == "tp")
with tempfile.NamedTemporaryFile(suffix=".grb2") as f:
    f.write(get(base + ".grib2", (rec["_offset"], rec["_length"]))); f.flush()
    with rasterio.open(f.name) as s:
        tp = s.read(1).astype(np.float64) * 1000                 # m → mm, 721 × 1440, rows 90 → −90, columns −180 → 179.75
assert tp.shape == (721, 1440), tp.shape
mm = tp[:720].clip(0).reshape(360, 2, 720, 2).mean(axis=(1, 3))
q = np.where(mm < 1, 0, np.rint(mm)).astype(int)
out = {"header": {"cycle": cycle, "hours": HOURS, "nx": 720, "ny": 360, "lo1": -179.875, "la1": 89.875, "dx": 0.5, "dy": 0.5,
                  "units": "mm (total precipitation, rain + snow as water, 0.5° mean)",
                  "source": "ECMWF IFS open data 0.25° (CC BY 4.0), the run of Footing's feed"},
          "data": q.ravel().tolist()}
json.dump(out, open(a.out, "w"), separators=(",", ":"))
print(f"rain6d: run {cycle}, 0–{HOURS} h, world max {tp.max():.0f} mm (0.25°), cells ≥ 1 mm {int((q > 0).sum()):,} of {q.size:,}")
