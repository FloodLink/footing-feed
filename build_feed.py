#!/usr/bin/env python3
"""FloodLink map feed from the Footing API (owner 2026-12-15: a dedicated FloodLink repo reads Footing's output; the map shades
the Districts holding places above normal). Fetches every Locality above normal at `certain` in Footing's latest run
(GET /api/v1/flood/above-normal, paged), groups them by their District, writes footing_districts.json:
  {"run": {...}, "generated": ISO time, "districts": {district_uid: {"name", "region", "iso3", "localities": n,
   "places": [{name, flagged, normal_high}, … the 6 most flagged]}}}
Only what the map's popup shows (owner 2026-12-16: the public file carries no more of Footing's output than the map does).
The map joins it to the district tiles by uid (districts.pmtiles, property `uid`). No key in the browser: the key lives in
the repo's secret FOOTING_API_KEY.
Runs hourly in FloodLink's footing-feed repo (GitHub Actions), which publishes it to GitHub Pages and never commits it (only
the latest run is public, no archive). --published URL: stop (exit code 3) when the feed already published there holds
Footing's latest run.
  FOOTING_API_KEY=… python build_feed.py [--out footing_districts.json] [--base https://app.footing.land] [--published URL]
"""
import argparse, datetime as dt, json, os, sys, urllib.parse, urllib.request

PAGE, MAX_PLACES = 1000, 6


def fetch(base, key, offset, limit=PAGE):
    q = urllib.parse.urlencode({"level": "locality", "tier": "certain", "limit": limit, "offset": offset})
    req = urllib.request.Request(f"{base}/api/v1/flood/above-normal?{q}", headers={"Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def group(pages):
    run, out = pages[0]["run"], {}
    for p in (x for pg in pages for x in pg["places"]):
        d = p.get("district") or {"uid": p["uid"], "name": p["name"]}          # a District standing in as Locality
        t = p["tiers"]["certain"]
        e = out.setdefault(d["uid"], {"name": d["name"], "region": (p.get("region") or {}).get("name"), "iso3": p["country"],
                                      "localities": 0, "places": []})
        e["localities"] += 1
        e["places"].append({"name": p["name"], "flagged": t["flagged_buildings"], "normal_high": t["normal_high"]})
    for e in out.values():
        e["places"] = sorted(e["places"], key=lambda x: -x["flagged"])[:MAX_PLACES]
    return {"run": run, "generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "definition": "Districts holding at least one locality above its normal flood risk (Footing, experimental): "
                          "buildings within reach of the forecast water ≥ 10 and ≥ 5 % above the place's high ordinary-weather "
                          "normal. Not a severity or damage forecast.",
            "attribution": pages[0].get("attribution"), "districts": out}


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--out", default="footing_districts.json"); ap.add_argument("--base", default="https://app.footing.land")
    ap.add_argument("--published", help="URL of the feed already published; exit 3 if it holds Footing's latest run")
    a = ap.parse_args(); key = os.environ.get("FOOTING_API_KEY") or sys.exit("FOOTING_API_KEY is not set")
    if a.published:
        try:
            with urllib.request.urlopen(f"{a.published}?ts={dt.datetime.now().timestamp():.0f}", timeout=30) as r:
                have = (json.load(r).get("run") or {}).get("cycle")
        except Exception as ex:          # nothing published yet (404) or unreadable: build it
            have = None; print(f"published feed not read ({ex}); building")
        latest = fetch(a.base, key, 0, limit=1)["run"]["cycle"]
        if have == latest:
            print(f"{latest}: already published, nothing to do"); sys.exit(3)
    pages = [fetch(a.base, key, 0)]
    while sum(len(p["places"]) for p in pages) < pages[0]["count"]:
        pages.append(fetch(a.base, key, PAGE * len(pages)))
    feed = group(pages)
    json.dump(feed, open(a.out, "w"), ensure_ascii=False, separators=(",", ":"))
    print(f"{feed['run']['cycle']}: {pages[0]['count']} localities in {len(feed['districts'])} districts → {a.out}")


if __name__ == "__main__":
    main()
