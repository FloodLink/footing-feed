#!/usr/bin/env python3
"""The PROPOSED alert stages replayed on past model runs (owner 2026-12-21: always compare the new method with today's,
by source: GFS only, ECMWF only, either model, both must agree). Nothing is posted; this only counts what would be sent.
Proposal: hydrology/floodlink/PROPOSAL_ALERT_STAGES.md (Footing repo).

1. Scores (cached per run under <state>/stages/runs/): for every GFS and ECMWF run, FloodLink's own formula and places
   (cities15000.csv, FRisk > 8.4; raw = FRisk × rain_6h / 80 × soil multiplier 0.95–1.8, soil = 0–10 cm water ÷ 0.6;
   bands 6.5 / 12 / 24) on every 6-hour window (valid 00/06/12/18 UTC) from the run's publication to 78 h after it.
   GFS = NOAA archive on AWS (6-hour APCP buckets, SOILW 0–0.1 m); ECMWF = open-data archive on AWS (tp differences,
   vsw level 1 with the shadow's land fill). Soil is taken at the first window and held for all windows (it moves slowly).
   A run counts as published at its measured time (GFS +3:30; ECMWF 00/12Z +7:34, 06/18Z +6:27) + PROC processing.
2. Stages (re-run on the whole cache each time): at each publication, every place's level for a window = that variant's
   level (gfs, ecmwf, either = the higher of the two, both = the lower). Then, per place:
   - Watch (map only, no message): a window 24–72 h ahead at Medium or above.
   - Warning: a window starting within 24 h (or under way) at Medium or above → message "Warning" (its lead = window
     start − now; under MIN_LEAD_H it is counted as late). Higher level → "Upgrade" at once.
   - Lower: only after 2 publications in a row below the level by the dead band (score < 80 % of the level's floor); a
     Warning dropping below Medium before its window starts → "Withdrawn". Other drops change the map only.
   - Draining: the event's last window has ended → held HOLD_H (24 h, the floor until drainage times are measured),
     then "All clear" if nothing at Medium is forecast within 24 h. New Medium rain while draining → "Warning" again.
   - Observed rain ("Now") is not in this replay yet: there is no observed-rain source chosen.
   Messages: ONE thread per region-event (country + region, as FloodLink clusters today). It opens with "Warning" (its lead
   is the region's first), "Upgrade" when the region's level rises (at once), "Update" naming towns that joined (at most
   one per RATE_H = 6 h), and closes with "All clear" (or, if no window ever started, on the map only: Withdrawn is never tweeted) when its last town is
   clear. A single town dropping or clearing while others remain changes the map only.
Writes <state>/stages/messages.json: {"from", "to", "variants": {name: {"messages": [...], "stats": {...}}}, "runs": [...]}.

  python3 floodlink_stages.py --state <dir> [--max-runs 300] [--days 30] [--warmup-days 2]      (numpy, pandas, pygrib)
  past period: --end 2024-11-01T00:00 --days 5 --work valencia   (Valencia DANA, 29 Oct 2024)
"""
import argparse, json, math, os, sys, tempfile, time, urllib.request, warnings
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np, pandas as pd, pygrib

HERE = Path(__file__).resolve().parent
GFS = "https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.{d}/{c}/atmos/gfs.t{c}z.pgrb2.0p25.f{f:03d}"
EC = "{h}/{d}/{c}z/ifs/0p25/{s}/{d}{c}0000-{f}h-{s}-fc"
EC_HOSTS = ("https://storage.googleapis.com/ecmwf-open-data",   # Google mirror first: 00/12Z, not throttled (22 Dec)
            "https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com")   # AWS: every run, but answers 503 to most requests at busy times
DELAY = {"gfs": {0: 210, 6: 210, 12: 210, 18: 210}, "ecmwf": {0: 454, 6: 387, 12: 454, 18: 387}}   # minutes, measured
PROC = timedelta(minutes=15)
AHEAD_H = 78                     # windows starting up to 72 h ahead, scored to their end
WARN_H, WATCH_H, MIN_LEAD_H, HOLD_H, RATE_H = 24, 72, 6, 24, 6
RISK_THRESHOLD, RAIN_UNIT_MM, SOIL_MIN, SOIL_MAX = 8.4, 80.0, 0.95, 1.8
BANDS = [(24.0, 4), (12.0, 3), (6.5, 2)]                     # Extreme, High, Medium (Low/None are not kept)
FLOOR = {2: 6.5, 3: 12.0, 4: 24.0}
LV = ["None", "Low", "Medium", "High", "Extreme"]
DEAD_BAND = 0.8
VARIANTS = ("gfs", "ecmwf", "either", "both")


def get(url, rng=None, tries=int(os.environ.get("FEED_TRIES", 12))):   # the ECMWF bucket answers 503 to about half the requests at busy times (21 Dec); past-flood runs use fewer tries and a second pass
    h = {"User-Agent": "footing-feed (FloodLink stages replay)"}
    if rng: h["Range"] = f"bytes={rng[0]}-{rng[1]}"
    for k in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=120) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (403, 404) or k == tries - 1: raise
        except Exception:
            if k == tries - 1: raise
        time.sleep(min(5 * 2 ** k, 60))


def decode(b):
    with tempfile.NamedTemporaryFile(suffix=".grb2") as fh:
        fh.write(b); fh.flush()
        g = pygrib.open(fh.name)
        v = np.ma.filled(g.message(1).values.astype(np.float32), np.nan)
        g.close()
    assert v.shape == (721, 1440), v.shape
    return v


def gfs_field(cyc, f, var, level, rng_txt=None):
    base = GFS.format(d=f"{cyc:%Y%m%d}", c=f"{cyc:%H}", f=f)
    idx = get(base + ".idx").decode().splitlines()
    for i, l in enumerate(idx):
        p = l.split(":")
        if p[3] == var and p[4] == level and (rng_txt is None or p[5] == rng_txt):
            end = int(idx[i + 1].split(":")[1]) - 1 if i + 1 < len(idx) else ""
            return decode(get(base, (int(p[1]), end)))
    raise KeyError(f"{var} {level} {rng_txt} not in {base}")


def ec_field(cyc, f, param, levelist=None):
    """Older runs (Valencia, Oct 2024): 06/18Z sit in stream scda, and soil is swvl1 (0-7 cm), not vsw level 1."""
    tries = [(h, s) for h in EC_HOSTS for s in ("oper", "scda")]
    for h, s in tries:
        base = EC.format(h=h, d=f"{cyc:%Y%m%d}", c=f"{cyc:%H}", f=f, s=s)
        try:
            idx = [json.loads(l) for l in get(base + ".index").decode().splitlines()]
            break
        except urllib.error.HTTPError:
            if (h, s) == tries[-1]: raise
    if param == "vsw" and not any(r["param"] == "vsw" for r in idx):
        param, levelist = "swvl1", None
    for r in idx:
        if r["param"] == param and (levelist is None or r.get("levelist") == levelist):
            return decode(get(base + ".grib2", (r["_offset"], r["_offset"] + r["_length"] - 1)))
    raise KeyError(f"{param} not in {base}")


def land_fill(v, passes=4):        # as floodlink_ecmwf.py: sea cells (vsw 0) take their land neighbours' mean
    v = np.where(v > 0, v, np.nan)
    for _ in range(passes):
        p = np.pad(v, 1, mode="edge"); p[:, 0], p[:, -1] = p[:, -2], p[:, 1]
        nb = np.stack([p[1 + i:p.shape[0] - 1 + i, 1 + j:p.shape[1] - 1 + j] for i in (-1, 0, 1) for j in (-1, 0, 1)])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            v = np.where(np.isnan(v), np.nanmean(nb, axis=0), v)
    return np.nan_to_num(v)


def published(model, cyc):
    return cyc + timedelta(minutes=DELAY[model][cyc.hour]) + PROC


def score_run(model, cyc, P):
    """{window start ISO: {place index: raw score}} for the places at Medium or above."""
    pub = published(model, cyc)
    first = math.ceil((pub - cyc).total_seconds() / 3600 / 6) * 6 + 6         # first window starting after publication
    ends = [n for n in range(first, first + AHEAD_H + 1, 6)]
    if model == "gfs":
        soil = gfs_field(cyc, ends[0], "SOILW", "0-0.1 m below ground")
        rain = {n: gfs_field(cyc, n, "APCP", "surface", f"{n - 6}-{n} hour acc fcst") for n in ends}
        il = P["ilat"], P["ilon_gfs"]
    else:
        soil = land_fill(ec_field(cyc, ends[0], "vsw", "1"))
        tp = {0: np.zeros((721, 1440), np.float32)}
        for n in sorted({e - 6 for e in ends} | set(ends)):
            if n > 0:
                try:
                    tp[n] = ec_field(cyc, n, "tp") * 1000
                except urllib.error.HTTPError:          # 2024 06/18Z (scda) runs stop at 90 h: later windows are past Watch
                    if n <= 90: raise
        ends = [n for n in ends if n in tp and n - 6 in tp]
        rain = {n: np.maximum(tp[n] - tp[n - 6], 0) for n in ends}
        il = P["ilat"], P["ilon_ec"]
    s = np.clip(np.nan_to_num(soil[il], nan=0.0) / 0.6, 0, 1)
    mult = P["frisk"] * (SOIL_MIN + s * (SOIL_MAX - SOIL_MIN)) / RAIN_UNIT_MM
    out = {}
    for n in ends:
        sc = np.nan_to_num(rain[n][il]) * mult
        hit = np.nonzero(sc >= 6.5)[0]
        out[f"{cyc + timedelta(hours=n - 6):%Y-%m-%dT%H}"] = {int(i): round(float(sc[i]), 2) for i in hit}
    return out


def level(sc):
    return next((l for f, l in BANDS if sc >= f), 0)


def places():
    df = pd.read_csv(HERE / "floodlink_engine" / "cities15000.csv")
    df = df[df["FRisk"] > RISK_THRESHOLD].reset_index(drop=True)
    lat, lon = df["Latitude"].to_numpy(float), df["Longitude"].to_numpy(float)
    return {"frisk": df["FRisk"].to_numpy(float), "ilat": np.clip(np.rint((90 - lat) / 0.25).astype(int), 0, 720),
            "ilon_gfs": np.rint((lon % 360) / 0.25).astype(int) % 1440, "ilon_ec": np.rint((lon + 180) / 0.25).astype(int) % 1440,
            "name": [fix(x) for x in df["Name"]], "country": [fix(x) for x in df["Country"]], "region": [fix(x) for x in df["region"]]}


def fix(v):                        # as the engine's clean_text: repair names read as Latin-1 ("ParanÃ¡" → "Paraná")
    v = "" if pd.isna(v) else str(v).strip()
    if any(x in v for x in ("Ã", "Â")):
        try:
            v = v.encode("latin1").decode("utf-8") or v
        except Exception:
            pass
    return v


def simulate(variant, runs, cache, P, t_from):
    """The stage machine for one variant over every publication; returns its messages and stats."""
    pubs = sorted({(r["pub"], r["model"], r["cycle"]) for r in runs})
    latest = {}
    st = {}                                    # place → {"lv", "end", "below", "drain_until", "thread", "start"}
    msgs, leads, watch_days = [], [], defaultdict(set)
    mapev = defaultdict(lambda: defaultdict(int))  # day → {kind: places}: what the live map shows change, Watch included
    threads = {}                               # (country, region) → open thread id
    for pub_s, model, cyc in pubs:
        latest[model] = cache[f"{model}_{cyc}"]
        t = datetime.fromisoformat(pub_s)
        if variant in ("gfs", "ecmwf") and model != variant:
            continue
        sources = [latest[variant]] if variant in ("gfs", "ecmwf") else ([latest["gfs"], latest["ecmwf"]] if len(latest) == 2 else None)
        if not sources:
            continue
        # every window still to come or under way, per place: the variant's score
        win = defaultdict(dict)                # place → {window start: score}
        keys = set().union(*[s.keys() for s in sources])
        for w in keys:
            ws = datetime.fromisoformat(w).replace(tzinfo=timezone.utc)
            if ws + timedelta(hours=6) <= t or ws > t + timedelta(hours=WATCH_H):
                continue
            parts = [s.get(w, {}) for s in sources]
            ids = set().union(*[set(p) for p in parts]) if variant != "both" else set.intersection(*[set(map(int, p)) for p in parts])
            for i in ids:
                vals = [p.get(i, p.get(str(i), 0.0)) for p in parts]
                win[int(i)][ws] = max(vals) if variant != "both" else min(vals)
        out = defaultdict(list)                # (country, region, kind) → [(place, level, lead)]
        for i in set(win) | set(st):
            ws = win.get(i, {})
            near = {w: s for w, s in ws.items() if w <= t + timedelta(hours=WARN_H)}
            for w, s in ws.items():
                if w > t + timedelta(hours=WARN_H) and t >= t_from:
                    watch_days[f"{t:%Y-%m-%d}"].add(i)
            cur = max(near.values(), default=0.0)
            e = st.get(i)
            if e is None or e.get("drain_until"):
                if level(cur) >= 2:
                    w0 = min(w for w, s in near.items() if level(s) >= 2)
                    lead = (w0 - t).total_seconds() / 3600
                    st[i] = {"lv": level(cur), "end": max(w for w, s in near.items() if level(s) >= 2) + timedelta(hours=6),
                             "below": 0, "start": w0}
                    out[(P["country"][i], P["region"][i], "Warning")].append((i, level(cur), max(lead, 0.0)))
                elif e and t >= e["drain_until"]:
                    out[(P["country"][i], P["region"][i], "All clear")].append((i, e["lv"], None))
                    del st[i]
                continue
            # under Warning
            hits = [w for w, s in near.items() if level(s) >= 2]
            if hits:
                e["end"] = max(e["end"], max(hits) + timedelta(hours=6))
            if level(cur) > e["lv"]:
                e["lv"], e["below"] = level(cur), 0
                out[(P["country"][i], P["region"][i], "Upgrade")].append((i, e["lv"], None))
            elif cur < DEAD_BAND * FLOOR[e["lv"]]:
                e["below"] += 1
                if e["below"] >= 2:
                    e["below"] = 0
                    if level(cur) < 2 and t < e["start"]:
                        out[(P["country"][i], P["region"][i], "Withdrawn")].append((i, e["lv"], None))
                        del st[i]
                        continue
                    if level(cur) >= 2:
                        if t >= t_from and level(cur) < e["lv"]:
                            mapev[f"{t:%Y-%m-%d}"]["Downgrade"] += 1
                        e["lv"] = level(cur)            # map only
            else:
                e["below"] = 0
            if not hits and t >= e["end"]:
                e["drain_until"] = e["end"] + timedelta(hours=HOLD_H)
        # ---- one thread per region-event (proposal §4): place changes become at most one message per region
        emit = t >= t_from
        if emit:
            for (_, _, kind), lst in out.items():
                mapev[f"{t:%Y-%m-%d}"][kind] += len(lst)
        ev = defaultdict(lambda: defaultdict(list))
        for (country, region, kind), lst in out.items():
            ev[(country, region)][kind] += lst
        active = defaultdict(list)
        for j, e in st.items():
            active[(P["country"][j], P["region"][j])].append(e["lv"])

        def send(key, kind, plist, lead=None):
            th = threads[key]
            th["last"] = t
            if not emit or kind == "Withdrawn":        # Withdrawn: on the map only, never tweeted (owner 2026-12-22)
                return
            m = {"at": f"{t:%Y-%m-%dT%H:%MZ}", "model": model, "change": kind, "country": key[0], "region": key[1],
                 "thread": th["id"], "level": LV[max(l for _, l in plist)], "places": [[P["name"][i], LV[l]] for i, l in plist]}
            if lead is not None:
                m["lead_h"] = round(lead, 1)
                leads.append(m["lead_h"])
            msgs.append(m)

        for key in set(ev) | set(threads):
            e_ = ev.get(key, {})
            th = threads.get(key)
            new = [(i, l) for i, l, _ in e_.get("Warning", [])]
            if th is None:
                if new:                                          # opens the thread
                    threads[key] = {"id": f"{t:%Y%m%d%H%M}-{key[0]}-{key[1]}", "lv": max(l for _, l in new), "last": t,
                                    "pending": {}, "places": dict(new), "cleared": False}
                    send(key, "Warning", new, lead=min(ld for _, _, ld in e_["Warning"]))
                continue
            th["cleared"] |= bool(e_.get("All clear"))
            for i, l, _ in e_.get("Warning", []) + e_.get("Upgrade", []):
                th["pending"][i] = l
                th["places"][i] = max(l, th["places"].get(i, 0))
            if not active.get(key):                              # its last place cleared or withdrawn: closes the thread
                # one closing tweet names every town, cleared or withdrawn; a thread that was only ever withdrawn closes on the map
                send(key, "All clear" if th["cleared"] else "Withdrawn", sorted(th["places"].items(), key=lambda x: -x[1]))
                del threads[key]
                continue
            lv_now = max(active[key])
            if lv_now > th["lv"]:                                # upgrades go out at once
                th["lv"] = lv_now
                send(key, "Upgrade", list(th["pending"].items()) or [(i, l) for i, l in th["places"].items() if l == lv_now])
                th["pending"] = {}
            elif th["pending"] and t - th["last"] >= timedelta(hours=RATE_H):   # new towns: at most one update per 6 h
                send(key, "Update", list(th["pending"].items()))
                th["pending"] = {}
    leads.sort()
    days = max(1.0, (datetime.fromisoformat(pubs[-1][0]) - t_from).total_seconds() / 86400) if pubs else 1.0
    for d, v in watch_days.items():
        mapev[d]["Watch"] = len(v)
    return msgs, {k: dict(v) for k, v in sorted(mapev.items())}, {"messages": len(msgs), "per_day": round(len(msgs) / days, 1), "threads": len({m["thread"] for m in msgs if m["thread"]}),
                  "warnings": len(leads), "lead_median_h": leads[len(leads) // 2] if leads else None,
                  "late_share": round(sum(l < MIN_LEAD_H for l in leads) / len(leads), 2) if leads else None,
                  "watch_places_per_day": round(sum(len(v) for v in watch_days.values()) / max(1, len(watch_days)), 1)}


ap = argparse.ArgumentParser()
ap.add_argument("--state", required=True)
ap.add_argument("--max-runs", type=int, default=16)
ap.add_argument("--days", type=int, default=30)
ap.add_argument("--warmup-days", type=int, default=2)
ap.add_argument("--end", help="replay a past period ending here (ISO UTC, e.g. 2024-11-01T00:00) instead of now")
ap.add_argument("--work", default="stages", help="folder under --state (another name keeps a past replay apart)")
a = ap.parse_args()
work = Path(a.state).resolve() / a.work
(work / "runs").mkdir(parents=True, exist_ok=True)
now = datetime.fromisoformat(a.end).replace(tzinfo=timezone.utc) if a.end else datetime.now(timezone.utc)
t_from = (now - timedelta(days=a.days)).replace(minute=0, second=0, microsecond=0)
t_from = t_from.replace(hour=t_from.hour // 3 * 3)
P = places()
print(f"{len(P['frisk'])} places (FRisk > {RISK_THRESHOLD})")

# ---- 1. score the runs not cached yet (oldest first), within the period + warm-up
want = []
c = (t_from - timedelta(days=a.warmup_days)).replace(hour=0)
while c <= now:
    for m in ("gfs", "ecmwf"):
        if published(m, c) <= now and not (work / "runs" / f"{m}_{c:%Y%m%d%H}.json").exists():
            want.append((m, c))
    c += timedelta(hours=6)
for m, c in want[:a.max_runs]:
    t0 = time.time()
    try:
        sc = score_run(m, c, P)
        (work / "runs" / f"{m}_{c:%Y%m%d%H}.json").write_text(json.dumps(sc, separators=(",", ":")))
        print(f"{m} {c:%Y-%m-%d %H}Z: {sum(len(v) for v in sc.values())} place-windows ≥ Medium, {round(time.time() - t0)} s")
    except Exception as e:
        print(f"❌ {m} {c:%Y-%m-%d %H}Z: {e}")
print(f"{max(0, len(want) - a.max_runs)} runs left to score")
keep = f"{t_from - timedelta(days=a.warmup_days + 1):%Y%m%d%H}"
for f in (work / "runs").glob("*.json"):
    if f.stem.split("_")[1] < keep:
        f.unlink()

# ---- 2. the stages, per variant, on everything cached
cache, runs = {}, []
for f in sorted((work / "runs").glob("*.json")):
    m, cy = f.stem.split("_")
    cdt = datetime.strptime(cy, "%Y%m%d%H").replace(tzinfo=timezone.utc)
    cache[f.stem] = {w: {int(k): v for k, v in d.items()} for w, d in json.loads(f.read_text()).items()}
    runs.append({"model": m, "cycle": cy, "pub": published(m, cdt).isoformat()})
out = {"from": f"{t_from:%Y-%m-%dT%H:%MZ}", "to": f"{now:%Y-%m-%dT%H:%MZ}", "runs": sorted(r["model"] + "_" + r["cycle"] for r in runs),
       "rules": {"warning_h": WARN_H, "watch_h": WATCH_H, "min_lead_h": MIN_LEAD_H, "hold_h": HOLD_H, "dead_band": DEAD_BAND},
       "variants": {}}
for v in VARIANTS:
    msgs, mp, stats = simulate(v, runs, cache, P, t_from)
    out["variants"][v] = {"messages": msgs, "map": mp, "stats": stats}
    print(v, stats)
(work / "messages.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
