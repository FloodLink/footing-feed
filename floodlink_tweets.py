"""Every tweet FloodLink/FloodLink actually sent, rebuilt from the history of its tweet log (owner 2026-12-21: compare what is
tweeted today with what the new alert stages would send). FloodLink's tweeted_alerts_cluster.json keeps only each place's
LAST tweet, so the log alone undercounts; each commit of it is one run, and a place whose tweet_id changed between two
versions was tweeted in that run. Read-only on FloodLink/FloodLink (public raw files + the commits API).

Writes <state>/tweets/sent.json: {"updated", "last_sha", "prev" (the newest version's place → [tweet_id, level, resolved]),
"tweets": [{"id", "at", "change", "level", "places": [[name, country, level], …]}]}, newest last, KEEP_DAYS kept.
Each run only reads the commits since the last one it saw.

  python3 floodlink_tweets.py --state _alerts        (GITHUB_TOKEN in the environment for the commits API)
"""
import argparse, json, os, sys, time, urllib.request
from datetime import datetime, timedelta, timezone

REPO, PATH = "FloodLink/FloodLink", "tweeted_alerts_cluster.json"
KEEP_DAYS = 90
FIRST_DAYS = 30                                  # how far back the first run rebuilds
LEVELS = ["None", "Low", "Medium", "High", "Extreme"]


def get(url, tries=4):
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


def commits(since):                              # oldest first
    out, page = [], 1
    while True:
        b = json.loads(get(f"https://api.github.com/repos/{REPO}/commits?path={PATH}&since={since}&per_page=100&page={page}"))
        out += [(c["sha"], c["commit"]["committer"]["date"]) for c in b]
        if len(b) < 100:
            return out[::-1]
        page += 1


def version(sha):
    d = json.loads(get(f"https://raw.githubusercontent.com/{REPO}/{sha}/{PATH}"))
    return {k: [v.get("tweet_id"), v.get("tweeted_level") or v.get("risk_level") or "None", bool(v.get("resolved")),
                v.get("name", ""), v.get("country", ""), v.get("last_tweeted_at")] for k, v in d.items()}


def change(old, level):
    if not old or old[2] or old[1] not in ("Medium", "High", "Extreme"):
        return "New"
    a, b = LEVELS.index(level) if level in LEVELS else 0, LEVELS.index(old[1]) if old[1] in LEVELS else 0
    return "Upgrade" if a > b else "Downgrade" if a < b else "Same"


ap = argparse.ArgumentParser()
ap.add_argument("--state", required=True)
args = ap.parse_args()
out_dir = os.path.join(args.state, "tweets")
os.makedirs(out_dir, exist_ok=True)
fn = os.path.join(out_dir, "sent.json")
now = datetime.now(timezone.utc)
st = json.load(open(fn)) if os.path.exists(fn) else None

if st:
    new = [c for c in commits(st["updated"]) if c[0] != st["last_sha"]]
    seen = {c[0] for c in new}
    prev = {k: v for k, v in st["prev"].items()}
    tweets = st["tweets"]
else:                                            # first run: the version just before the window is the baseline
    since = (now - timedelta(days=FIRST_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    before = json.loads(get(f"https://api.github.com/repos/{REPO}/commits?path={PATH}&until={since}&per_page=1"))
    prev = {k: v[:3] for k, v in version(before[0]["sha"]).items()} if before else {}
    new, tweets = commits(since), []
print(f"{len(new)} new versions of {PATH}")

last_sha, last_at = (st["last_sha"], st["updated"]) if st else (None, now.strftime("%Y-%m-%dT%H:%M:%SZ"))
for sha, at in new:
    try:
        cur = version(sha)
    except Exception as e:                       # a version that will not load: skip it, the next one still diffs
        print(f"skip {sha[:8]}: {e}")
        continue
    by_id = {}
    for k, v in cur.items():
        tid = v[0]
        if not tid or (k in prev and prev[k][0] == tid):
            continue
        t = by_id.setdefault(tid, {"id": tid, "at": v[5] or at, "places": [], "changes": []})
        t["places"].append([v[3], v[4], v[1]])
        t["changes"].append(change(prev.get(k), v[1]))
    for t in by_id.values():                    # one tweet = one region cluster; its kind = the strongest change in it
        ch = t.pop("changes")
        t["change"] = next((c for c in ("Upgrade", "New", "Downgrade", "Same") if c in ch), "New")
        t["level"] = max((p[2] for p in t["places"]), key=lambda l: LEVELS.index(l) if l in LEVELS else 0)
        tweets.append(t)
    prev = {k: v[:3] for k, v in cur.items()}
    last_sha, last_at = sha, at
    print(f"{at} {sha[:8]}: {len(by_id)} tweets")

cut = (now - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%dT%H:%M")
tweets = sorted((t for t in tweets if t["at"][:16] >= cut), key=lambda t: t["at"])
json.dump({"updated": last_at, "last_sha": last_sha, "prev": prev, "tweets": tweets},
          open(fn, "w"), ensure_ascii=False, separators=(",", ":"))
print(f"{len(tweets)} tweets kept ({KEEP_DAYS} days) → {fn}")
