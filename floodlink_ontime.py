#!/usr/bin/env python3
"""FloodLink's tweets as they WOULD have been sent with every run on time (owner 2026-12-21: compare what is tweeted today,
what today's rules would tweet without GitHub's dropped and late runs, and what the new alert stages would send).

FloodLink's own engine (floodlink_engine/, byte-identical to FloodLink/FloodLink's livefloodengine_cluster.py on 2026-12-21)
is run once per slot of its schedule (cron "0 */3 * * *": 00, 03, … 21 UTC), with:
  - the clock set to the slot (+ SLOT_LAG for a start without delay),
  - NOAA GFS from the public archive on AWS (noaa-gfs-bdp-pds, the same files NOMADS serves), and a run counted as
    published only from cycle + GFS_DELAY (measured 17–18 Dec: first steps at ~+3:29), so the engine falls back to the
    previous cycle exactly as it does live,
  - the X client replaced by a recorder: each tweet the engine would post gets an id and is kept; nothing is posted,
  - the 60 s wait between tweets skipped.
The first run starts from FloodLink's real state (its map, comparison and tweet log at the last commit before the first
slot), so the 24 h cooldown and the open entries in its tweet log carry over as they were.
Writes <state>/ontime/: the engine's files, tweets.json ({"tweets": [...], "slots": [...]}, KEEP_DAYS kept) and done.json.
Each slot also keeps "mapev": what its live map showed change (floodlink_map.diff: New / Upgrade / Downgrade / Ended).

  python3 floodlink_ontime.py --state _alerts [--max-runs 8] [--days 30]      (needs numpy, pandas, pygrib)
  past period: --end 2024-11-01T00:00 --days 5 --max-runs 40 --work valencia_ontime   (empty start state)
"""
import argparse, gzip, json, os, sys, time, types, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
AWS = "https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.{d}/{c}/atmos/gfs.t{c}z.pgrb2.0p25.f{f:03d}"
FL_RAW = "https://raw.githubusercontent.com/FloodLink/FloodLink/{sha}/{path}"
GFS_DELAY = timedelta(minutes=210)
SLOT_LAG = timedelta(minutes=5)
KEEP_DAYS = 90
STATE_FILES = ("map_alerts.json", "alerts_comparison_cluster.json", "tweeted_alerts_cluster.json")


def get(url, rng=None, tries=5):
    h = {"User-Agent": "footing-feed (FloodLink on-time replay)"}
    if rng: h["Range"] = f"bytes={rng[0]}-{rng[1]}"
    if "api.github.com" in url and os.environ.get("GITHUB_TOKEN"):
        h["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    for k in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=120) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404 or k == tries - 1: raise
        except Exception:
            if k == tries - 1: raise
        time.sleep(5 * 2 ** k)


ap = argparse.ArgumentParser()
ap.add_argument("--state", required=True)
ap.add_argument("--max-runs", type=int, default=8)
ap.add_argument("--days", type=int, default=30)
ap.add_argument("--end", help="replay a past period ending here (ISO UTC) instead of now; starts from an empty state")
ap.add_argument("--work", default="ontime", help="folder under --state (another name keeps a past replay apart)")
a = ap.parse_args()
work = Path(a.state).resolve() / a.work
work.mkdir(parents=True, exist_ok=True)
now = datetime.fromisoformat(a.end).replace(tzinfo=timezone.utc) if a.end else datetime.now(timezone.utc)
done_f, tw_f = work / "done.json", work / "tweets.json"
log = json.loads(tw_f.read_text()) if tw_f.exists() else {"tweets": [], "slots": []}

if done_f.exists():
    last = datetime.fromisoformat(json.loads(done_f.read_text())["last_slot"])
else:                                            # seed from FloodLink's real state just before the first slot
    last = (now - timedelta(days=a.days)).replace(minute=0, second=0, microsecond=0)
    last = last.replace(hour=last.hour // 3 * 3)
    until = (last + SLOT_LAG).strftime("%Y-%m-%dT%H:%M:%SZ")
    for p in STATE_FILES:
        if a.end:                                # a past period (before FloodLink existed): empty state
            (work / p).write_bytes(b"{}"); continue
        c = json.loads(get(f"https://api.github.com/repos/FloodLink/FloodLink/commits?path={p}&until={until}&per_page=1"))
        (work / p).write_bytes(get(FL_RAW.format(sha=c[0]["sha"], path=p)) if c else b"{}")
        print(f"seed {p} from FloodLink {c[0]['sha'][:8] if c else '(none)'}")
    print(f"seeded at {last:%Y-%m-%d %H:%MZ}")

slots = []
t = last + timedelta(hours=3)
while t + SLOT_LAG + timedelta(minutes=10) <= now and len(slots) < a.max_runs:
    slots.append(t); t += timedelta(hours=3)
if not slots:
    print("no slot due"); sys.exit(0)

# ---- the engine, with the clock, the GFS source and the X client replaced
SLOT = [None]


class SimDT(datetime):
    @classmethod
    def utcnow(cls):
        return cls.fromtimestamp((SLOT[0] + SLOT_LAG).timestamp(), timezone.utc).replace(tzinfo=None)

    @classmethod
    def now(cls, tz=None):
        d = cls.fromtimestamp((SLOT[0] + SLOT_LAG).timestamp(), timezone.utc)
        return d.astimezone(tz) if tz else d.replace(tzinfo=None)


def download_gfs_file(date, cycle, fhr):
    """Drop-in for the engine's NOMADS download: the same records (APCP surface, SOILW 0–0.1 m) cut from the AWS file by
    its .idx, or None if the run was not published yet at the slot (the engine then takes the previous cycle)."""
    cdt = datetime.strptime(date + cycle, "%Y%m%d%H").replace(tzinfo=timezone.utc)
    if SLOT[0] + SLOT_LAG < cdt + GFS_DELAY:
        return None
    base = AWS.format(d=date, c=cycle, f=fhr)
    try:
        idx = get(base + ".idx").decode().splitlines()
    except Exception as e:
        print(f"no {base}.idx ({e})"); return None
    offs = [int(l.split(":")[1]) for l in idx]
    out = b""
    for i, l in enumerate(idx):
        f = l.split(":")
        if (f[3] == "APCP" and f[4] == "surface") or (f[3] == "SOILW" and f[4] == "0-0.1 m below ground"):
            out += get(base, (offs[i], offs[i + 1] - 1 if i + 1 < len(offs) else ""))
    path = f"gfs_{cycle}_f{fhr:03d}.grb2"
    Path(path).write_bytes(out)
    return path


def record(change, level, places, quote):
    tid = f"sim{SLOT[0]:%Y%m%d%H}-{len(record.now) + 1}"
    record.now.append({"id": tid, "at": f"{SLOT[0] + SLOT_LAG:%Y-%m-%dT%H:%MZ}", "change": change, "level": level,
                       "places": places, "quote": quote})
    return tid


def fake_alert(change_type, alert, quote_tweet_id=None):
    return record(change_type, alert["dynamic_level"], [[alert.get("name", ""), alert.get("country", ""), alert["dynamic_level"]]],
                  quote_tweet_id)


def fake_region(region_key, alerts_in_region, client=None, change_type=None, quote_tweet_id=None):
    return record(change_type or eng.cluster_change_type(alerts_in_region), eng.cluster_level(alerts_in_region),
                  [[x.get("name", ""), x.get("country", ""), x["dynamic_level"]] for _, x in alerts_in_region], quote_tweet_id)


def stub_tweepy():
    """As in floodlink_ecmwf.py: tweepy importable, posting impossible."""
    t = types.ModuleType("tweepy"); e = types.ModuleType("tweepy.errors")
    for n in ("Forbidden", "TooManyRequests", "Unauthorized", "TweepyException"):
        setattr(e, n, type(n, (Exception,), {}))
    t.errors = e
    t.Client = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("replay: no X client"))
    sys.modules["tweepy"] = t; sys.modules["tweepy.errors"] = e


stub_tweepy()
os.environ["TWITTER_ENABLED"] = "false"
sys.path.insert(0, str(HERE / "floodlink_engine"))
import livefloodengine_cluster as eng            # noqa: E402
from floodlink_map import diff, on_map           # noqa: E402

eng.datetime = SimDT
eng.download_gfs_file = download_gfs_file
eng.tweet_alert, eng.tweet_region_cluster = fake_alert, fake_region
eng.time = types.SimpleNamespace(time=time.time, sleep=lambda s: None)
eng.TWITTER_ENABLED = True                       # so its tweet branch runs; the client below can only record
eng.create_client = lambda: types.SimpleNamespace(get_me=lambda **k: None)
eng.CSV_PATH = str(HERE / "floodlink_engine" / "cities15000.csv")
eng.COMPARISON_HISTORY = 1
os.chdir(work)
cmp_gz = work / "alerts_comparison_cluster.json.gz"
if cmp_gz.exists():
    (work / "alerts_comparison_cluster.json").write_bytes(gzip.decompress(cmp_gz.read_bytes()))

for s in slots:
    SLOT[0], record.now = s, []
    t0 = time.time()
    before = on_map(json.loads(Path("map_alerts.json").read_text())) if Path("map_alerts.json").exists() else {}
    try:
        eng.main()
        ok = True
    except SystemExit:
        ok = True
    except Exception as e:
        print(f"❌ slot {s:%Y-%m-%d %H}Z failed: {e}"); ok = False
    for g in Path(".").glob("gfs_*.grb2"):
        g.unlink()
    m = json.loads(Path("map_alerts.json").read_text()) if Path("map_alerts.json").exists() else {}
    log["tweets"] += record.now
    log["slots"].append({"at": f"{s:%Y-%m-%dT%H:%MZ}", "ok": ok, "tweets": len(record.now),
                         "map": sum(1 for x in m.get("alerts", []) if not x.get("resolved")), "mapev": diff(before, on_map(m)),
                         "secs": round(time.time() - t0)})
    print(f"slot {s:%Y-%m-%d %H}Z: {len(record.now)} tweets, {round(time.time() - t0)} s")
    last = s

cut = f"{now - timedelta(days=KEEP_DAYS):%Y-%m-%dT%H:%M}"
log["tweets"] = [x for x in log["tweets"] if x["at"] >= cut]
log["slots"] = [x for x in log["slots"] if x["at"] >= cut]
tw_f.write_text(json.dumps(log, ensure_ascii=False, separators=(",", ":")))
done_f.write_text(json.dumps({"last_slot": last.isoformat()}))
p = work / "alerts_comparison_cluster.json"
if p.exists():
    cmp_gz.write_bytes(gzip.compress(p.read_bytes(), 9)); p.unlink()
(work / "alerts_comparison_cluster_1.json").unlink(missing_ok=True)
print(f"done to {last:%Y-%m-%d %H}Z; {len(log['tweets'])} simulated tweets kept")
