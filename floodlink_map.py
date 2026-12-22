#!/usr/bin/env python3
"""What FloodLink's live map showed change, day by day (owner 2026-12-22: the /admin message charts get a second view, the
live map, since a change can suit the map and not X). Rebuilt from each saved version of FloodLink's map_alerts.json, the
map's own file (read-only on FloodLink/FloodLink), the same way floodlink_tweets.py rebuilds the tweets.

A place is on the map while it is not resolved and its map_level is Medium or above. Between two versions each place is:
  New (it appears), Upgrade / Downgrade (its map_level changes), Ended (it leaves: resolved or dropped from the file).
diff() is shared with floodlink_ontime.py, which counts the same events for the on-time replay.

Writes <state>/tweets/map.json: {"updated", "last_sha", "prev" (place → level), "days": {day: {kind: places}}}, KEEP_DAYS kept.

  python3 floodlink_map.py --state _alerts        (GITHUB_TOKEN in the environment for the commits API)
"""
import argparse, json, os, time, urllib.request
from datetime import datetime, timedelta, timezone

LEVELS = ["None", "Low", "Medium", "High", "Extreme"]
REPO, PATH = "FloodLink/FloodLink", "map_alerts.json"
KEEP_DAYS, FIRST_DAYS = 90, 30


def on_map(data):
    """map_alerts.json → {place: level} for the places shown at Medium or above."""
    out = {}
    for a in (data or {}).get("alerts", []):
        lv = a.get("map_level") or a.get("current_level") or "None"
        if not a.get("resolved") and lv in LEVELS[2:]:
            out[f"{float(a['latitude']):.4f},{float(a['longitude']):.4f}"] = lv
    return out


def diff(old, new):
    """{kind: places} between two on_map() results."""
    ev = {}
    add = lambda k: ev.__setitem__(k, ev.get(k, 0) + 1)
    for k, lv in new.items():
        if k not in old:
            add("New")
        elif lv != old[k]:
            add("Upgrade" if LEVELS.index(lv) > LEVELS.index(old[k]) else "Downgrade")
    for k in old:
        if k not in new:
            add("Ended")
    return ev


def get(url, tries=4):                          # as floodlink_tweets.py
    h = {"User-Agent": "footing-feed"}
    if "api.github.com" in url and os.environ.get("GITHUB_TOKEN"):
        h["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=60) as r:
                return r.read()
        except Exception as e:
            if i == tries - 1:
                raise
            print(f"retry {url}: {e}")
            time.sleep(5 * (i + 1))


def commits(since, path):                        # oldest first
    out, page = [], 1
    while True:
        b = json.loads(get(f"https://api.github.com/repos/{REPO}/commits?path={path}&since={since}&per_page=100&page={page}"))
        out += [(c["sha"], c["commit"]["committer"]["date"]) for c in b]
        if len(b) < 100:
            return out[::-1]
        page += 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", required=True)
    args = ap.parse_args()
    fn = os.path.join(args.state, "tweets", "map.json")
    os.makedirs(os.path.dirname(fn), exist_ok=True)
    now = datetime.now(timezone.utc)
    st = json.load(open(fn)) if os.path.exists(fn) else None
    if st:
        new = [c for c in commits(st["updated"], PATH) if c[0] != st["last_sha"]]
        prev, days, last_sha, last_at = st["prev"], st["days"], st["last_sha"], st["updated"]
    else:
        since = (now - timedelta(days=FIRST_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
        b = json.loads(get(f"https://api.github.com/repos/{REPO}/commits?path={PATH}&until={since}&per_page=1"))
        prev = on_map(json.loads(get(f"https://raw.githubusercontent.com/{REPO}/{b[0]['sha']}/{PATH}"))) if b else {}
        new, days, last_sha, last_at = commits(since, PATH), {}, None, since
    print(f"{len(new)} new versions of {PATH}")
    for sha, at in new:
        try:
            cur = on_map(json.loads(get(f"https://raw.githubusercontent.com/{REPO}/{sha}/{PATH}")))
        except Exception as e:
            print(f"skip {sha[:8]}: {e}")
            continue
        d = days.setdefault(at[:10], {})
        for k, n in diff(prev, cur).items():
            d[k] = d.get(k, 0) + n
        prev, last_sha, last_at = cur, sha, at
    cut = f"{now - timedelta(days=KEEP_DAYS):%Y-%m-%d}"
    days = {k: v for k, v in sorted(days.items()) if k >= cut}
    json.dump({"updated": last_at, "last_sha": last_sha, "prev": prev, "days": days}, open(fn, "w"), separators=(",", ":"))
    print(f"{len(days)} days kept → {fn}")
